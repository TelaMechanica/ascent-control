#include "vision_qt_adapter.h"
#include "vision_qt.h"

static constexpr uint64_t owner = 123000;
static constexpr unsigned bytes = VISION_W * VISION_H * 4;
struct header {
  uint32_t spec[8];
  uint64_t lengths[6];
  uint32_t active, reserved[9];
};
static_assert(sizeof(header) == 120);
static void save(const char *path, const void *buf, size_t n) {
  QFile file(path);
  CHECK(file.open(QIODevice::WriteOnly | QIODevice::Truncate));
  CHECK(file.write(static_cast<const char *>(buf), qint64(n)) == qint64(n));
  file.close();
}
static uint64_t now_ms() {
  timespec t;
  CHECK(!clock_gettime(CLOCK_MONOTONIC, &t));
  return uint64_t(t.tv_sec) * 1000 + t.tv_nsec / 1000000;
}
static unsigned seq;
static void publish(uint32_t ink = 0xff31c7dd, unsigned age = 0) {
  ++seq;
  std::vector<uint32_t> buf((sizeof(header) + 3 * bytes) / 4);
  header h{{0x32414d41, 3, 120, VISION_W, VISION_H, VISION_W * 4, 3, 1},
           {bytes, buf.size() * 4, owner, seq, now_ms() - age, seq},
           (seq - 1) % 3,
           {}};
  memcpy(buf.data(), &h, sizeof h);
  auto *plane = buf.data() + (sizeof h + h.active * bytes) / 4;
  for (unsigned i = 23; i <= 156; ++i)
    plane[i * 320 + 100] = plane[i * 320 + 219] = ink;
  plane[90 * 320 + 160] = 0x80ff0000;
  save("run/outline/ascent_outline_frame.bin", buf.data(), buf.size() * 4);
}
static QByteArray ack() {
  QFile f("run/presentation");
  if (!f.open(QIODevice::ReadOnly))
    return {};
  return f.readAll();
}
static void prepare(QWidget *host, unsigned w, unsigned h) {
  host->setFixedSize(w, h);
  host->setAutoFillBackground(true);
  auto palette = host->palette();
  palette.setColor(QPalette::Window, QColor(0x22, 0x44, 0x66));
  host->setPalette(palette);
  QObject::connect(host, &QObject::destroyed,
                   [](QObject *o) { visual_release(o); });
  host->show();
  QApplication::processEvents();
}
int main(int argc, char **argv) {
  umask(077);
  QApplication app(argc, argv);
  CHECK(argc == 2 && qgetenv("QT_QPA_PLATFORM") == "offscreen");
  const unsigned s = unsigned(std::atoi(argv[1]));
  CHECK(s && s <= 6);
  unsigned w = s * 320, h = s * 180;
  QTemporaryDir root;
  CHECK(root.isValid() && QDir::setCurrent(root.path()));
  CHECK(QDir().mkpath("run/outline"));
  QWidget *host = new QWidget;
  prepare(host, w, h);
  auto *other = new QLabel(host);
  other->setGeometry(3, 3, 10, 10);
  other->setStyleSheet("background:#ccbbaa;");
  other->show();
  auto tick = [&](bool menu = false, bool usable = true) {
    visual_tick(host, usable, w, h, menu);
    QApplication::processEvents();
  };
  auto grab = [&]() { return host->grab().toImage(); };
  const QImage original = grab();
  CHECK(original.pixel(6, 6) == 0xffccbbaa);
  reader_supported = false;
  tick();
  CHECK(ack().isEmpty() && !labels);
  reader_supported = true;
  tick();
  CHECK(ack().endsWith(" 0 0 0\n") && !allocations && !labels);
  save("run/instance", &owner, sizeof owner);
  publish();
  tick();
  CHECK(ack().contains(" 123000 1 "));
  auto *active = label(visual_label());
  CHECK(active && active->isVisible() && active->parentWidget() == host);
  CHECK(active->testAttribute(Qt::WA_TransparentForMouseEvents) &&
        active->focusPolicy() == Qt::NoFocus);
  CHECK(host->childAt(5, 5) == other);
  CHECK(labels == 1 && allocations == 3);
  for (unsigned i = 0; i < 4; ++i) {
    uint32_t mark = i % 2 ? 0xffe37532 : 0xff31c7dd;
    publish(mark);
    tick();
    QImage result = grab();
    CHECK(result.size() == original.size());
    for (int y = 0; y < result.height(); ++y)
      for (int x = 0; x < result.width(); ++x) {
        auto c = unsigned(x) / s, r = unsigned(y) / s;
        uint32_t expected =
            (c == 100 || c == 219) && r >= 23 && r <= 156
                ? mark
                : (c == 160 && r == 90 ? 0xff912233 : original.pixel(x, y));
        CHECK(result.pixel(x, y) == expected);
      }
  }
  CHECK(labels == 1 && allocations == 3);
  publish();
  tick();
  CHECK(active->isVisible());
  tick(true);
  CHECK(grab() == original && !active->isVisible() &&
        ack().endsWith(" 0 0 0\n"));
  tick();
  CHECK(!active->isVisible() && grab() == original &&
        ack().endsWith(" 0 0 0\n"));
  publish();
  tick();
  CHECK(active->isVisible());
  publish(0xff00ffff, 81);
  tick();
  CHECK(grab() == original && !active->isVisible() &&
        ack().endsWith(" 0 0 0\n"));
  publish();
  tick();
  CHECK(active->isVisible());
  CHECK(QFile::remove("run/instance"));
  tick();
  CHECK(grab() == original && !active->isVisible());
  save("run/instance", &owner, sizeof owner);
  publish();
  tick();
  CHECK(active->isVisible());
  convert = false;
  publish();
  tick();
  CHECK(grab() == original && ack().isEmpty());
  convert = true;
  publish();
  tick();
  CHECK(active->isVisible());
  tick(false, false);
  CHECK(grab() == original && ack().isEmpty());
  publish();
  tick();
  CHECK(active->isVisible());
  delete host;
  CHECK(!visual_label() && !Visual.verified_parent);
  host = new QWidget;
  prepare(host, w, h);
  publish();
  tick();
  CHECK(visual_label() && labels == 2 && allocations == 4);
  CHECK(grab().pixel(s * 100, s * 71) == 0xff31c7dd);
  visual_tick(host, 1, w + 1, h, 0);
  CHECK(!label(visual_label())->isVisible() && ack().isEmpty());
  delete host;
  delete static_cast<QPixmap *>(Visual.pixmap);
  delete static_cast<QImage *>(Visual.image);
  // Use the application-owned child directly. No display hook or other widget
  // provides any of its frames. Verify the actual Qt surface, including loss.
  host = new QWidget;
  prepare(host, w, h);
  const QImage clean = grab();
  auto *child = new ascent::VisionLayer(*host);
  CHECK(child->testAttribute(Qt::WA_TransparentForMouseEvents));
  CHECK(child->focusPolicy() == Qt::NoFocus);
  publish();
  CHECK(child->tick(true) == 1);
  auto rendered = grab();
  for (unsigned y = 0; y < h; ++y) {
    for (unsigned x = 0; x < w; ++x) {
      unsigned col = x / s, row = y / s;
      if (col == 160 && row == 90) {
        CHECK(rendered.pixel(x, y) == 0xff912233);
        continue;
      }
      bool jamb = (col == 100 || col == 219) && row >= 23 && row <= 156;
      CHECK(rendered.pixel(x, y) == (jamb ? 0xff31c7dd : clean.pixel(x, y)));
    }
  }
  publish();
  CHECK(child->tick(true) == 1);
  CHECK(child->tick(false) == 0 && grab() == clean);
  CHECK(child->tick(true) == 0 && grab() == clean);
  publish(0xff00ffff, 81);
  CHECK(child->tick(true) == 0 && grab() == clean);
  publish();
  CHECK(child->tick(true) == 1);
  CHECK(QFile::remove("run/instance"));
  CHECK(child->tick(true) == 0 && grab() == clean);
  host->setFixedSize(w + 1, h);
  CHECK(child->tick(true) == -1 && child->isHidden());
  delete host;
  printf("Qt %s %ux%u checked %u pixels, alpha, menu, loss, expired, failure, "
         "parent change\n",
         qVersion(), w, h, 4 * w * h);
}
