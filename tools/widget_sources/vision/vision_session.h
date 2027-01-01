/* App-owned Qt 5 receiver integration on Linux. Construct one per video
 * surface on the GUI thread. The image owner supplies the verified boot
 * identity and calls start only after mounting the approved runtime.
 * Neither the desktop nor a widget chooses a program or a startup path. */
#ifndef ASCENT_VISION_SESSION_H
#define ASCENT_VISION_SESSION_H
#include "vision_qt.h"
#include "vision_target.h"
#include <QCryptographicHash>
#include <QElapsedTimer>
#include <QFile>
#include <QFileInfo>
#include <QPointer>
#include <QProcess>
#include <QTimer>
#include <QSaveFile>
#include <sys/file.h>
#include <cerrno>
#include <csignal>
#include <fcntl.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace ascent {
struct VisionBoot {
  QByteArray model, hardware, firmware, bootId;
  bool displayAuthorized = false;
};

class VisionSession final : public QObject {
 public:
  enum class State { Stopped, Starting, Ready, Failed };

  explicit VisionSession(QWidget &surface) : QObject(&surface), video(&surface) {
    timer.setTimerType(Qt::PreciseTimer);
    timer.setInterval(activeMs);
    connect(&timer, &QTimer::timeout, this, [this] { refresh(); });
    connect(&child, qOverload<int, QProcess::ExitStatus>(&QProcess::finished),
            this, [this] {
      if (state_ == State::Starting || state_ == State::Ready)
        finish(State::Failed);
    });
    connect(qApp, &QCoreApplication::aboutToQuit, this, [this] { stop(); });
  }
  ~VisionSession() override { stop(); }
  State state() const { return state_; }

  // The platform owner verified both executables in begin() and released
  // the upgrade lock before starting this approved application.
  bool startManaged(const VisionBoot &boot) {
    if (state_ != State::Stopped || lockFd >= 0 || !matches(boot))
      return false;
    const QString dir = QFileInfo(target::host).absolutePath();
    const auto runtime = QFileInfo(dir).absolutePath();
    int fd = ::open(QFile::encodeName(runtime), O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
      return false;
    if (flock(fd, LOCK_SH | LOCK_NB)) {
      ::close(fd);
      return false;
    }
    lockFd = fd;
    const QString executable = dir + "/display";
    // Keep the board/service binding in the executable for release pairing.
    const auto binding = QByteArray::fromRawData(target::binding, sizeof(target::binding) - 1);
    QFile ticket(dir + "/ticket");
    if (QFileInfo("/proc/self/exe").canonicalFilePath() != executable ||
        QFileInfo(executable).canonicalFilePath() != executable ||
        !binding.endsWith(target::digest) ||
        QFileInfo(ticket).canonicalFilePath() != ticket.fileName() ||
        !ticket.open(QIODevice::ReadOnly)) {
      unlock();
      return false;
    }
    auto state = ticket.read(65);
    trial = state == boot.bootId;
    if ((!trial && state != "ready") || !start(boot)) {
      unlock();
      trial = false;
      return false;
    }
    return true;
  }

  // Success means the launch was requested. Wait for Ready before Load.
  bool start(const VisionBoot &boot) {
    if (state_ != State::Stopped || !video || !matches(boot))
      return false;
    // A managed installation must pass the boot ticket and application
    // identity checks even if an older caller tries the direct entry point.
    if (lockFd < 0) {
      const QString ticket = QFileInfo(target::host).absolutePath() + "/ticket";
      struct stat info{};
      if (!lstat(QFile::encodeName(ticket), &info) || errno != ENOENT)
        return false;
    }
    QFile image;
    if (!openImage(image))
      return false;
    QProcessEnvironment environment;
    environment.insert(QStringLiteral("LC_ALL"), QStringLiteral("C"));
    child.setProcessEnvironment(environment);
    child.setStandardInputFile(QProcess::nullDevice());
    child.setStandardOutputFile(QProcess::nullDevice());
    child.setStandardErrorFile(QProcess::nullDevice());
    state_ = State::Starting;
    // Keep the checked inode open across process creation. No second path
    // lookup can substitute a different release between hashing and launch.
    child.start(QStringLiteral("/proc/self/fd/") + QString::number(image.handle()),
                {QStringLiteral("serve"), QString::fromLatin1(target::profile)});
    if (!child.waitForStarted(1000) || !matches(boot) ||
        child.state() != QProcess::Running || state_ != State::Starting) {
      finish(State::Failed);
      return false;
    }
    deadline.start();
    timer.start(activeMs);
    return true;
  }

  // Called by the video owner for each new visible picture and immediately
  // on menu entry or source loss. Idle ticks cannot renew picture visibility.
  void picture(bool visible) {
    if (state_ != State::Ready)
      return;
    if (visible) {
      pictureAge.start();
      if (timer.interval() != activeMs)
        refresh();
    } else if (pictureAge.isValid()) {
      pictureAge.invalidate();
      refresh();
    }
  }
  void stop() { finish(State::Stopped); }

 private:
  // No need for full-rate blank submissions while idle. A new picture
  // wakes the renderer immediately. Timer ticks never renew a picture.
  static constexpr int activeMs = 10, idleMs = 100;
  class Child final : public QProcess {
    const pid_t owner = getpid();
    void setupChildProcess() override {
      if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != owner)
        _exit(1);
    }
  } child;
  int lockFd = -1;
  void unlock() {
    if (lockFd >= 0)
      ::close(lockFd);
    lockFd = -1;
  }
  bool trial = false;
  bool confirmTrial() {
    const auto dir = QFileInfo(target::host).absolutePath();
    QSaveFile ticket(dir + "/ticket");
    if (lockFd < 0 || !ticket.open(QIODevice::WriteOnly) ||
        fchmod(ticket.handle(), 0600) || ticket.write("ready", 5) != 5 ||
        !ticket.flush() || fsync(ticket.handle()) || !ticket.commit())
      return false;
    int fd = ::open(QFile::encodeName(dir), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0)
      return false;
    bool ok = !fsync(fd);
    ::close(fd);
    return ok;
  }
  QPointer<QWidget> video;
  QPointer<VisionLayer> layer;
  State state_ = State::Stopped;
  QTimer timer;
  QElapsedTimer deadline, pictureAge;

  static bool matches(const VisionBoot &b) {
    if (!b.displayAuthorized || b.model != target::model ||
        b.hardware != target::hardware || b.firmware != target::firmware ||
        b.bootId.size() != 36)
      return false;
    QFile current(QStringLiteral("/proc/sys/kernel/random/boot_id"));
    return current.open(QIODevice::ReadOnly) && current.read(38) == b.bootId + '\n';
  }

  static bool openImage(QFile &image) {
    const QString path = QString::fromLatin1(target::host);
    if (QFileInfo(path).canonicalFilePath() != path)
      return false;
    int fd = ::open(target::host, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0)
      return false;
    if (!image.open(fd, QIODevice::ReadOnly, QFileDevice::AutoCloseHandle)) {
      ::close(fd);
      return false;
    }
    struct stat info{};
    if (fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_uid != geteuid() ||
        info.st_nlink != 1 || (info.st_mode & 07777) != 0700 ||
        info.st_size != target::bytes)
      return false;
    QCryptographicHash hash(QCryptographicHash::Sha256);
    return hash.addData(&image) && hash.result().toHex() == target::digest;
  }

  bool ownsEndpoint() const {
    // The supervisor accepts connections only after acquiring the unique
    // runtime lock. Do not tick a renderer for another service instance.
    const sockaddr_un address{AF_UNIX, "/tmp/ascent-vision-v1/manager.sock"};
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0)
      return false;
    struct ucred peer{};
    socklen_t size = sizeof peer;
    bool ours = !::connect(fd, reinterpret_cast<const sockaddr *>(&address),
                           sizeof address) &&
                !getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &size) &&
                size == sizeof peer && peer.uid == geteuid() &&
                peer.pid > 0 && peer.pid == child.processId();
    ::close(fd);
    return ours;
  }

  void refresh() {
    if (state_ != State::Starting && state_ != State::Ready)
      return;
    if (!video || child.state() != QProcess::Running) {
      finish(State::Failed);
      return;
    }
    if (state_ == State::Starting) {
      if (deadline.elapsed() > 3000) {
        finish(State::Failed);
        return;
      }
      if (!video->isVisible() || !ownsEndpoint())
        return;
      layer = new VisionLayer(*video);
    }
    const bool show = pictureAge.isValid() && pictureAge.elapsed() < VISION_FRESH_MS;
    if (!layer || layer->tick(show) < 0) {
      // A stale frame is a normal rejection. A subsequent blank submission
      // must succeed before we can remain an available display.
      pictureAge.invalidate();
      if (!layer || layer->tick(false) < 0) {
        finish(State::Failed);
        return;
      }
    }
    const int interval = pictureAge.isValid() ? activeMs : idleMs;
    if (interval != timer.interval())
      timer.setInterval(interval);
    if (trial && !confirmTrial()) {
      finish(State::Failed);
      return;
    }
    trial = false;
    state_ = State::Ready;
  }

  void finish(State result) {
    trial = false;
    state_ = result;
    timer.stop();
    pictureAge.invalidate();
    if (layer) {
      layer->hide();
      delete layer.data();
    }
    if (child.state() != QProcess::NotRunning) {
      child.terminate();
      if (!child.waitForFinished(1800)) {
        child.kill();
        child.waitForFinished(500);
      }
    }
    unlock();
  }
};
}  // namespace ascent
#endif
