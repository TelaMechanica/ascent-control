/* Optional source module inside the shared Max Qt display owner. Only the
 * existing GUI thread touches Qt. The host controls parent choice and menu
 * priority. No widget executable owns a window or supplies a Qt object. */
#include "vision.h"

int visual_reader_supported(void);

static struct {
  ascent_vision reader;
  uint32_t layer[VISION_W * VISION_H];
  void *parent, *verified_parent, *label, *image, *pixmap;
  unsigned width, height;
  int showing, blocked;
} Visual;

static void *visual_label(void) {
  return __atomic_load_n(&Visual.label, __ATOMIC_ACQUIRE);
}

/* The owner's existing destruction notification runs before storage reuse.
 * Forget an expired child without calling any Qt method on it. */
static void visual_release(void *object) {
  if (object &&
      object == __atomic_load_n(&Visual.verified_parent, __ATOMIC_ACQUIRE))
    __atomic_store_n(&Visual.verified_parent, (void *)0, __ATOMIC_RELEASE);
  if (object && object == visual_label())
    __atomic_store_n(&Visual.label, (void *)0, __ATOMIC_RELEASE);
}

static void visual_hide(void) {
  void *label = visual_label();
  if (label && Visual.showing && Q_hide)
    Q_hide(label);
  Visual.showing = 0;
}

static int visual_allocate(void *parent, unsigned w, unsigned h) {
  if (Visual.blocked || !parent)
    return 0;
  /* Retain at most one raster and one pixmap for the life of the process.
   * An unsupported change of screen mode requires a new host instance. */
  if (!Visual.image) {
    Visual.blocked = 1;
    Visual.image = Q_new(4096);
    Visual.pixmap = Q_new(4096);
    if (!Visual.image || !Visual.pixmap)
      return 0;
    Q_img(Visual.image, (int)w, (int)h, QIMAGE_FORMAT_ARGB32);
    if (!Q_bits(Visual.image))
      return 0;
    Q_pm_ctor(Visual.pixmap);
    Visual.width = w;
    Visual.height = h;
    Visual.blocked = 0;
  }
  if (w != Visual.width || h != Visual.height)
    return 0;
  if (!visual_label()) {
    void *label = Q_new(4096);
    if (!label) {
      Visual.blocked = 1;
      return 0;
    }
    int rect[4] = {0, 0, (int)w - 1, (int)h - 1};
    Q_label(label, parent, 0);
    __atomic_store_n(&Visual.label, label, __ATOMIC_RELEASE);
    Visual.parent = parent;
    Visual.showing = 0;
    Q_attr(label, QT_WA_TRANSPARENT_FOR_MOUSE_EVENTS, 1);
    Q_focus(label, QT_NO_FOCUS);
    Q_align(label, QT_ALIGN_CENTER);
    Q_fixed(label, (int)w, (int)h);
    Q_setgeom(label, rect);
    Q_hide(label);
  }
  return visual_label() && parent == Visual.parent;
}

static int visual_submit(void *parent, unsigned w, unsigned h) {
  if (!visual_allocate(parent, w, h))
    return 0;
  /* The 32-bit format has exactly width*4 bytes per row. QImage detaches
   * after conversion, so reacquire writable storage every time. */
  uint32_t *bits = (uint32_t *)Q_bits(Visual.image);
  if (!bits || (uintptr_t)bits % 4)
    return 0;
  unsigned scale = w / VISION_W;
  for (unsigned y = 0; y < h; ++y) {
    const uint32_t *in = Visual.layer + (y / scale) * VISION_W;
    uint32_t *out = bits + y * w;
    for (unsigned x = 0; x < VISION_W; ++x)
      for (unsigned j = 0; j < scale; ++j)
        *out++ = in[x];
  }
  if (!Q_pmconv(Visual.pixmap, Visual.image, 0))
    return 0;
  void *label = visual_label();
  if (!label)
    return 0;
  Q_setpix(label, Visual.pixmap);
  if (!Visual.showing) {
    Q_show(label);
    Visual.showing = 1;
  }
  Q_update(label);
  return 1;
}

/* No usable parent means no output acknowledgement. An obscuring menu on
 * the adopted parent is a successful transparent tick. */
static void visual_tick(void *parent, int usable, unsigned w, unsigned h,
                        int obscured) {
  if (!visual_reader_supported()) {
    visual_hide();
    return;
  }
  int supported =
      usable && parent && Q_hide && Q_setgeom && Real_delete &&
      Real_delete_sized && !Visual.blocked && w >= VISION_W && w <= 1920 &&
      !(w % VISION_W) && h == w / VISION_W * VISION_H &&
      (!Visual.image || (Visual.width == w && Visual.height == h)) &&
      (!visual_label() || Visual.parent == parent);
  if (supported)
    __atomic_store_n(&Visual.verified_parent, parent, __ATOMIC_RELEASE);
  int ink = ascent_vision_layer(&Visual.reader, Visual.layer,
                                sizeof Visual.layer, VISION_W, VISION_H,
                                4 * VISION_W, supported && !obscured);
  if (ink <= 0 || !supported) {
    visual_hide();
    ascent_vision_present(&Visual.reader, supported && ink == 0);
    return;
  }
  int submitted = visual_submit(parent, w, h);
  if (!ascent_vision_present(&Visual.reader, submitted))
    visual_hide();
}
