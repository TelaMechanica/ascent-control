#ifndef ASCENT_QT_ADAPTER_TEST_H
#define ASCENT_QT_ADAPTER_TEST_H
/* A real offscreen Qt5 surface in an isolated test process. Uses Qt APIs
 * directly. No receiver library or startup component is loaded. */
#include <QApplication>
#include <QDir>
#include <QFile>
#include <QImage>
#include <QLabel>
#include <QPixmap>
#include <QTemporaryDir>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <new>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <vector>
extern "C" {
#include "vision.h"
}

#define CHECK(x)                                                               \
  do {                                                                         \
    if (!(x)) {                                                                \
      std::fprintf(stderr, "line %d failed: %s\n", __LINE__, #x);              \
      std::abort();                                                            \
    }                                                                          \
  } while (0)
#define QT_WA_TRANSPARENT_FOR_MOUSE_EVENTS 51
#define QT_NO_FOCUS 0
#define QT_ALIGN_CENTER 0x84
#define QIMAGE_FORMAT_ARGB32 5
static_assert(sizeof(QLabel) <= 4096 && sizeof(QImage) <= 4096 &&
              sizeof(QPixmap) <= 4096);
static void visual_release(void *);
static bool convert = true;
static int labels, allocations;
static bool Real_delete = true, Real_delete_sized = true;
static bool reader_supported = true;
extern "C" int visual_reader_supported(void);
static int fixture_reader(void) {
  return reader_supported && visual_reader_supported();
}
static void *Q_new(size_t n) {
  ++allocations;
  return ::operator new(n);
}
static void Q_img(void *p, int w, int h, int f) {
  new (p) QImage(w, h, QImage::Format(f));
}
static uchar *Q_bits(void *p) { return static_cast<QImage *>(p)->bits(); }
static void Q_pm_ctor(void *p) { new (p) QPixmap; }
static void Q_label(void *p, void *parent, unsigned f) {
  auto *l = new (p) QLabel(static_cast<QWidget *>(parent), Qt::WindowFlags(f));
  ++labels;
  QObject::connect(l, &QObject::destroyed,
                   [](QObject *o) { visual_release(o); });
}
static QLabel *label(void *p) { return static_cast<QLabel *>(p); }
static void Q_attr(void *p, int a, int b) {
  label(p)->setAttribute(Qt::WidgetAttribute(a), b);
}
static void Q_focus(void *p, int a) {
  label(p)->setFocusPolicy(Qt::FocusPolicy(a));
}
static void Q_align(void *p, int a) {
  label(p)->setAlignment(Qt::Alignment(a));
}
static void Q_fixed(void *p, int w, int h) { label(p)->setFixedSize(w, h); }
static void (*Q_setgeom)(void *, const int *) = [](void *p, const int *r) {
  label(p)->setGeometry(QRect(QPoint(r[0], r[1]), QPoint(r[2], r[3])));
};
static void (*Q_hide)(void *) = [](void *p) { label(p)->hide(); };
static void Q_show(void *p) { label(p)->show(); }
static void Q_update(void *p) { label(p)->update(); }
static int Q_pmconv(void *p, const void *im, unsigned flags) {
  return convert &&
         static_cast<QPixmap *>(p)->convertFromImage(
             *static_cast<const QImage *>(im), Qt::ImageConversionFlags(flags));
}
static void Q_setpix(void *p, const void *pix) {
  label(p)->setPixmap(*static_cast<const QPixmap *>(pix));
}

#define visual_reader_supported fixture_reader
#include "max_layer.inc"
#undef visual_reader_supported

#endif
