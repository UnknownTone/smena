"""0.9.5: рендер в своём контексте OpenGL — не зависит от видимости главного окна (docs/build/18_PRAVKI_095.md).

Раньше кадр (сцена, выходной проход, REC) рисовался внутри превью (`GLPreview.paintGL`): свернул главное окно —
Qt не перерисовывает превью, окно вывода показывало старую текстуру, REC не получал кадров.

Теперь: контекст на QOffscreenSurface (общий с превью и окном вывода — AA_ShareOpenGLContexts), кадр — по таймеру
главного окна (`MainWindow.frame` → `RenderHost.frame`). Превью и окно вывода только показывают готовые текстуры.

Синхронизация между контекстами — fence (render/glx.py), в обе стороны, процессор не ждёт:
- рендер в конце кадра ставит метку `fence`; превью и вывод перед показом — glWaitSync на неё;
- превью и вывод после показа ставят свою метку (`consumed`); рендер в начале следующего кадра ждёт их —
  не перепишет текстуру, пока её ещё показывают.
Нет fence в драйвере — запасной путь glFlush (как раньше по сути, но без зависимости от вкладки ВЫВОД).

Потеря контекста (сброс драйвера, `isValid() == False`, makeCurrent не удался) — контекст и Renderer создаются
заново (текстуры фото подгрузятся из памяти), `epoch` +1: превью, вывод и REC берут новые объекты.
"""
import logging
import time

import moderngl
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QOffscreenSurface, QOpenGLContext, QSurfaceFormat

from smena.perfmon import MON
from smena.render import glx as GLX
from smena.render.gl import Renderer

log = logging.getLogger("smena.gl")
RETRY_S = 2.0                      # потерянный контекст — повторная попытка не чаще


class RenderHost(QObject):
    recreated = Signal()

    def __init__(self, size, parent=None):
        super().__init__(parent)
        self.size = tuple(size)
        self.qctx = None
        self.surface = None
        self.ctx = None
        self.renderer = None
        self.gl_renderer = ""
        self.extensions = set()
        self.glx = None
        self.timer = None
        self.epoch = 0
        self.frames = 0
        self.fence = None                  # метка последнего готового кадра
        self._old_fences = []
        self.consumers = {}                # имя → метка «показ закончен»
        self._lost_t = -1e9
        self._vram_t = 0.0
        self.error = ""
        self._create()

    # ------------------------------------------------------------- контекст
    def _create(self):
        try:
            share = QOpenGLContext.globalShareContext()
            q = QOpenGLContext()
            q.setFormat(share.format() if share else QSurfaceFormat.defaultFormat())
            if share:
                q.setShareContext(share)
            if not q.create():
                raise RuntimeError("контекст OpenGL не создан")
            s = QOffscreenSurface()
            s.setFormat(q.format())
            s.create()
            if not q.makeCurrent(s):
                raise RuntimeError("контекст OpenGL не стал текущим")
            self.qctx, self.surface = q, s
            q.aboutToBeDestroyed.connect(self._destroyed)
            self.ctx = moderngl.create_context()
            self.gl_renderer = self.ctx.info["GL_RENDERER"]
            self.extensions = set(self.ctx.extensions)
            self.glx = GLX.get()
            self.timer = GLX.GpuTimer(self.glx)
            self.renderer = Renderer(self.ctx, self.size)
            self.epoch += 1
            self.fence, self._old_fences, self.consumers = None, [], {}
            self.error = ""
            log.info("GL_RENDERER: %s, GL %s (рендер в своём контексте)", self.gl_renderer, self.ctx.version_code)
            MON.event("контекст рендера создан (№%d): %s, общий с окнами: %s", self.epoch, self.gl_renderer,
                      "да" if share and QOpenGLContext.areSharing(q, share) else "НЕТ")
        except Exception as e:                                      # noqa: BLE001
            self.error = f"ошибка GL: {e}"
            self.gl_renderer = self.error
            self.renderer = None
            log.exception("GL не инициализирован")

    def _destroyed(self):
        MON.event("контекст рендера уничтожается (№%d)", self.epoch)

    def make_current(self):
        if not self.qctx:
            return False
        if not self.qctx.isValid() or not self.qctx.makeCurrent(self.surface):
            self._lost()
            return False
        return True

    def done(self):
        if self.qctx:
            self.qctx.doneCurrent()

    def _lost(self):
        """Контекст потерян — пересоздать (не чаще RETRY_S)."""
        now = time.perf_counter()
        if now - self._lost_t < RETRY_S:
            return
        self._lost_t = now
        MON.event("⚠ контекст рендера потерян (№%d) — создаю заново", self.epoch)
        self.qctx = self.surface = self.ctx = self.renderer = None
        self._create()
        if self.renderer:
            self.recreated.emit()

    def key(self):
        """Меняется, когда текстуры сцены и выхода пересозданы (размер, новый контекст)."""
        r = self.renderer
        return (self.epoch, r.generation, r.size) if r else None

    # ------------------------------------------------------------- размер
    def resize(self, size):
        size = tuple(int(v) for v in size)
        old = self.size
        self.size = size
        if not self.renderer or not self.make_current():
            return
        v0 = self.glx.vram(self.extensions) if self.glx else {}
        self.renderer.resize(size)
        if self.renderer.postfx and self.renderer.postfx.size not in (None, size):
            self.renderer.postfx.release()                         # история эффектов прежнего размера — сразу
        self.ctx.finish()
        v1 = self.glx.vram(self.extensions) if self.glx else {}
        self.done()
        MON.event("смена разрешения рендера %s → %s; видеопамять свободно %s → %s МБ", old, size,
                  v0.get("free", "?"), v1.get("free", "?"))

    # ------------------------------------------------------------- кадр
    def frame(self, render_fn, after_fn=None):
        """Кадр: дождаться показов прошлого кадра (на видеокарте), сцена → выход → REC, метка готовности."""
        if not self.renderer:
            if self.qctx is None or not self.qctx.isValid():
                self._lost()
            return False
        if not self.make_current():
            return False
        t0 = time.perf_counter()
        g = self.glx
        for k, s in list(self.consumers.items()):                  # показы прошлого кадра закончены
            g.gpu_wait(s)
            g.delete(s)
        self.consumers.clear()
        self.timer.begin()
        try:
            render_fn(self.renderer)
            if after_fn:
                after_fn(self.renderer)
        finally:
            self.timer.end()
            if self.fence:
                self._old_fences.append(self.fence)
            self.fence = g.fence()
            while len(self._old_fences) > 2:
                g.delete(self._old_fences.pop(0))
            for ms in self.timer.collect():
                MON.time("gpu_frame", ms)
            if t0 - self._vram_t >= 1.0:
                self._vram_t = t0
                MON.vram = g.vram(self.extensions)
            self.done()
        self.frames += 1
        MON.count("render")
        MON.time("cpu_frame", (time.perf_counter() - t0) * 1000)
        return True

    def consumed(self, name, sync):
        """Окно показало кадр (его метка — после показа)."""
        old = self.consumers.pop(name, None)
        if old is not None and self.glx:
            self.glx.delete(old)
        if sync:
            self.consumers[name] = sync
