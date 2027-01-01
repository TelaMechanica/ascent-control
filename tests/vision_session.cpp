// Qt owns the real visual supervisor inside a temporary host fixture.
#include "vision_session.h"
#include <QThread>
#include <cstdio>
#include <ctime>
#include <vector>

#define CHECK(x) do { if (!(x)) { std::fprintf(stderr, "failed line %d\n", __LINE__); return 1; } } while (0)
using Session = ascent::VisionSession;
using State = Session::State;

template<class Check> bool until(Check check) {
  QElapsedTimer timer;
  timer.start();
  while (timer.elapsed() < 4500) {
    QApplication::processEvents();
    if (check())
      return true;
    QThread::msleep(2);
  }
  return false;
}

static int publish() {
  QFile lease("run/instance");
  uint64_t id = 0;
  CHECK(lease.open(QIODevice::ReadOnly));
  CHECK(lease.read(reinterpret_cast<char *>(&id), sizeof id) == sizeof id && id);
  constexpr unsigned bytes = VISION_W * VISION_H * 4;
  struct Header {
    uint32_t format[8];
    uint64_t data[6];
    uint32_t active, reserved[9];
  };
  static_assert(sizeof(Header) == 120);
  std::vector<uint32_t> image((sizeof(Header) + bytes * 3) / 4);
  timespec now;
  CHECK(!clock_gettime(CLOCK_MONOTONIC, &now));
  static unsigned seq = 0;
  ++seq;
  Header h{{0x32414d41,3,120,VISION_W,VISION_H,VISION_W*4,3,1},
           {bytes, image.size()*4, id, seq,
            uint64_t(now.tv_sec)*1000 + now.tv_nsec/1000000, seq},
           (seq-1)%3, {}};
  std::memcpy(image.data(), &h, sizeof h);
  image[(sizeof h + h.active * bytes) / 4 + 100] = 0xff00ffff;
  QFile frame("run/outline/ascent_outline_frame.bin");
  CHECK(frame.open(QIODevice::WriteOnly));
  CHECK(frame.write(reinterpret_cast<const char *>(image.data()), image.size()*4)
        == qint64(image.size()*4));
  return 0;
}

int main(int argc, char **argv) {
  umask(077);
  QApplication app(argc, argv);
  CHECK(qgetenv("QT_QPA_PLATFORM") == "offscreen");
  QFile id("/proc/sys/kernel/random/boot_id");
  CHECK(id.open(QIODevice::ReadOnly));
  ascent::VisionBoot boot{ascent::target::model, ascent::target::hardware,
                          ascent::target::firmware, id.readLine().trimmed(), true};
  QWidget host;
  host.setFixedSize(640,360);
  host.show();
  app.processEvents();
  auto clean = host.grab().toImage();
  Session session(host);
  auto bad = boot;
  bad.displayAuthorized = false;
  CHECK(!session.start(bad));
  bad = boot;
  bad.bootId[0] = 'X';
  CHECK(!session.start(bad));
  bad = boot;
  bad.model += ".other";
  CHECK(!session.start(bad));
  CHECK(!chmod(ascent::target::host, 0755));
  CHECK(!session.start(boot));
  CHECK(!chmod(ascent::target::host, 0700));
  CHECK(session.start(boot) && !session.start(boot));
  CHECK(until([&] { return session.state() == State::Ready; }));
  QWidget second;
  second.show();
  Session duplicate(second);
  CHECK(duplicate.start(boot) || duplicate.state() == State::Failed);
  CHECK(until([&] { return duplicate.state() == State::Failed; }));
  CHECK(session.state() == State::Ready && QFile::exists("run/presentation"));
  QProcess install;
  install.setStandardInputFile("stub");
  install.start(ascent::target::host,
                {"outline",ascent::target::profile,"install","0.1.0","-","-"});
  CHECK(install.waitForFinished(3000) && install.exitCode() == 0);
  CHECK(install.readAllStandardOutput().contains(" running "));
  auto ink = [&] { return host.grab().toImage().pixel(200,0) == 0xff00ffff; };
  CHECK(!publish());
  session.picture(true);
  CHECK(until(ink));
  session.picture(false);
  CHECK(host.grab().toImage() == clean);
  CHECK(!publish());
  session.picture(true);
  CHECK(until(ink));
  CHECK(until([&] { return host.grab().toImage() == clean; }));
  host.hide();
  CHECK(until([&] { return session.state() == State::Failed; }));
  CHECK(!QFile::exists("run/manager.sock") && !QFile::exists("run/instance"));
  CHECK(!session.start(boot));
  session.stop();
  host.show();
  CHECK(session.start(boot));
  CHECK(until([&] { return session.state() == State::Ready && QFile::exists("run/instance"); }));
  CHECK(host.grab().toImage() == clean);
  session.stop();
  CHECK(session.state() == State::Stopped && !QFile::exists("run/manager.sock"));
  CHECK(!QFile::exists("run/instance"));
  return 0;
}
