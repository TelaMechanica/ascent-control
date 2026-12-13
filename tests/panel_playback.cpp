// Host probe for the actual firmware decoder and compositors. RGB24 on stdout.
#include "Decoder.h"
#include <array>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <iterator>
#include <vector>
#ifdef TRACKER
#include "TrackerTitle.h"
#include "TrackerPortrait.h"
#else
#include "Rest.h"
#include "Wordmark.h"
#endif

using Picture = std::array<uint8_t, 160 * 80 * 3>;
static void output(const Picture& p) {
    if (std::fwrite(p.data(), 1, p.size(), stdout) != p.size()) std::exit(2);
}

int main(int argc, char** argv) {
    if (argc != 3) return 1;
    const int clip = std::atoi(argv[1]), frames = std::atoi(argv[2]);
    std::vector<uint8_t> data(std::istreambuf_iterator<char>(std::cin), {});
    openClip(data.data(), data.size());
    Picture rgb{};
    for (int n = 0; n < frames; ++n) {
        if (!nextPicture(rgb.data())) return 3;
#ifdef TRACKER
        trackerSubtitle(rgb.data());
#else
        rest::apply(rgb.data(), clip, n);
        if (clip == 1) wordmark::draw(rgb.data(), "?", -1);
#endif
        output(rgb);
    }
    if (nextPicture(nullptr)) return 4;
#ifdef TRACKER
    for (unsigned ms = 0; ms < 3200; ms += 40) {
        Picture hold = rgb;
        trackerPortraitWait(hold.data(), ms);
        output(hold);
    }
    for (unsigned ms = 0; ms <= trackerPortraitFadeMs; ms += 40) {
        Picture fade = rgb;
        trackerPortraitFade(fade.data(), ms);
        output(fade);
    }
#endif
}
