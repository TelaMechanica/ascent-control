/* Optional Qt 5 Widgets adapter. Create on the GUI thread as a child of
 * an application-owned video surface. The owner supplies current video
 * visibility on every display tick, including during source loss. */
#ifndef ASCENT_VISION_QT_H
#define ASCENT_VISION_QT_H
#include "vision_output.h"
#include <QApplication>
#include <QImage>
#include <QLabel>
#include <QPixmap>
#include <algorithm>
#include <cstring>
#include <utility>

namespace ascent {
class VisionLayer final : public QLabel {
 public:
  explicit VisionLayer(QWidget &video) : QLabel(&video) {
    setAttribute(Qt::WA_TransparentForMouseEvents);
    setFocusPolicy(Qt::NoFocus);
    setAlignment(Qt::AlignCenter);
    setMargin(0);
    hide();
  }

  int tick(bool video_visible) {
    auto *video = parentWidget();
    if (!video || !video->isVisible() || !video->updatesEnabled() ||
        !updatesEnabled() || video->devicePixelRatioF() != 1.0 ||
        video->width() < VISION_W || video->width() > 6 * VISION_W ||
        video->width() % VISION_W ||
        video->height() != (video->width() / VISION_W) * VISION_H) {
      withdraw(this);
      return -1;
    }
    bool visible = video_visible && !QApplication::activePopupWidget() &&
                   !QApplication::activeModalWidget();
    const ascent_vision_output output{this, replace, withdraw};
    return ascent_vision_tick(&reader, &output, pixels, sizeof pixels,
                              VISION_W, VISION_H, 4 * VISION_W, visible);
  }

 private:
  ascent_vision reader{};
  uint32_t pixels[VISION_W * VISION_H]{};

  static int withdraw(void *owner) {
    auto *layer = static_cast<VisionLayer *>(owner);
    if (!layer->isHidden()) {
      layer->hide();
      layer->clear();
    }
    return 1;
  }

  static int replace(void *owner, const uint32_t *p, unsigned w, unsigned h,
                     unsigned stride) {
    auto *layer = static_cast<VisionLayer *>(owner);
    const QRect target = layer->parentWidget()->rect();
    // Convert each source pixel once. Avoid scaling a straight-alpha
    // image and then premultiplying the entire expanded surface.
    QImage frame(target.size(), QImage::Format_ARGB32_Premultiplied);
    if (frame.isNull())
      return 0;
    const unsigned scale = unsigned(target.width()) / w;
    if (!scale || w * scale != unsigned(target.width()) ||
        h * scale != unsigned(target.height()))
      return 0;
    for (unsigned y = 0; y < h; ++y) {
      auto *line = reinterpret_cast<QRgb *>(frame.scanLine(int(y * scale)));
      const auto *source = p + y * (stride / sizeof(*p));
      for (unsigned x = 0; x < w; ++x)
        std::fill_n(line + x * scale, scale, qPremultiply(source[x]));
      for (unsigned row = 1; row < scale; ++row)
        std::memcpy(frame.scanLine(int(y * scale + row)), line, w * scale * sizeof(QRgb));
    }
    QPixmap pixmap = QPixmap::fromImage(std::move(frame), Qt::NoFormatConversion);
    if (pixmap.isNull() || pixmap.size() != target.size())
      return 0;
    if (layer->geometry() != target)
      layer->setGeometry(target);
    layer->setPixmap(pixmap);
    if (layer->isHidden())
      layer->show();
    return layer->isVisible() && layer->geometry() == target;
  }
};
}  // namespace ascent
#endif
