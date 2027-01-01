#include "graphics.h"
#include <assert.h>
#include <limits.h>

static void expiry_timer(void) {
  ac_graphics g;
  memset(&g, 0, sizeof(g));
  ac_graphics_config slow = {1, 0, 0, 1, 1, 2, 5, 500};
  ac_graphics_config fast = {2, 1, 0, 1, 1, 1, 30, 35};
  uint32_t ink = 0xffffffffu, dst[2] = {0, 0};
  assert(ac_graphics_register(&g, slow) && ac_graphics_register(&g, fast));
  assert(ac_graphics_expiry_delay_ms(&g, 100) == -1);
  assert(ac_graphics_publish(&g, 1, &ink, 1, 1, 1, 1, 100, 100));
  assert(ac_graphics_publish(&g, 2, &ink, 1, 1, 1, 1, 105, 110));
  assert(ac_graphics_draw(&g, dst, 2, 1, 2, 1, 111) == 1);
  assert(ac_graphics_expiry_delay_ms(&g, 111) == 29);
  assert(!ac_graphics_publish(&g, 2, &ink, 1, 1, 1, 2, 112, 112));
  assert(ac_graphics_expiry_delay_ms(&g, 139) == 1);
  assert(ac_graphics_expiry_delay_ms(&g, 140) == 0);
  /* Asking about the deadline must not consume the expiry event. */
  assert(g.clock_ms == 112 && g.ready && g.items[1].pixels == &ink);
  memset(dst, 0, sizeof(dst));
  assert(ac_graphics_draw(&g, dst, 2, 1, 2, 1, 140) == 1);
  assert(dst[0] == ink && dst[1] == 0);
  assert(ac_graphics_expiry_delay_ms(&g, 140) == 460);
  assert(ac_graphics_expiry_delay_ms(&g, 139) == 0);
  /* A poll with no new pixels can expire a different layer. */
  assert(!g.dirty);
  assert(ac_graphics_publish(&g, 2, &ink, 1, 1, 1, 3, 145, 145));
  assert(ac_graphics_draw(&g, dst, 2, 1, 2, 1, 145) == 1);
  assert(!ac_graphics_publish(&g, 1, &ink, 1, 1, 1, 1, 100, 180));
  assert(g.dirty && g.items[0].pixels == &ink && !g.items[1].pixels);
  assert(ac_graphics_expiry_delay_ms(&g, 180) == 420);
  assert(!ac_graphics_tick(&g, 0) && g.dirty);
  assert(ac_graphics_expiry_delay_ms(&g, 0) > 0);
  assert(ac_graphics_expiry_delay_ms(&g, 175) > 0);
  assert(ac_graphics_surface(&g, 0, 180));
  assert(ac_graphics_expiry_delay_ms(&g, 180) == -1);
  assert(ac_graphics_surface(&g, 1, 181));
  assert(ac_graphics_publish(&g, 1, &ink, 1, 1, 1, 2, 190, 190));
  assert(ac_graphics_unregister(&g, 1));
  assert(ac_graphics_expiry_delay_ms(&g, 190) == -1);
  assert(ac_graphics_publish(&g, 2, &ink, 1, 1, 1, 4, UINT64_MAX - 5, UINT64_MAX - 5));
  assert(ac_graphics_expiry_delay_ms(&g, UINT64_MAX) == 30);
}

int main(void) {
  expiry_timer();
  ac_graphics g;
  memset(&g, 0, sizeof(g));
  uint32_t dst[15], red = 0x80ff0000u, blue = 0xff0000ffu;
  ac_graphics_config a = {11, 1, 0, 3, 3, INT_MAX, 100, 35},
                     b = {4, -1, 1, 5, 2, INT_MIN, 20, 200};
  assert(ac_graphics_register(&g, b));
  assert(ac_graphics_register(&g, a));
  assert(!ac_graphics_register(&g, a));
  assert(ac_graphics_publish(&g, 11, &red, 1, 1, 1, 1, 98, 100));
  assert(ac_graphics_publish(&g, 4, &blue, 1, 1, 1, 1, 99, 100));
  memset(dst, 0, sizeof(dst));
  dst[1] = 0x01020304u;
  dst[9] = 123;
  assert(ac_graphics_draw(&g, dst, 4, 3, 5, 1, 100) == 1);
  assert(dst[1] == 0x01020304u && dst[9] == 123 && dst[0] == 0 &&
         dst[2] == red);
  assert(dst[5] == blue && dst[6] == 0xff80007fu && dst[13] == dst[6]);
  assert(!ac_graphics_publish(&g, 11, &blue, 1, 1, 1, 2, 105, 105));
  assert(!ac_graphics_publish(&g, 11, &blue, 1, 1, 1, 2, 105, 110));
  memset(dst, 0, sizeof(dst));
  assert(ac_graphics_draw(&g, dst, 4, 3, 5, 1, 133) == 1 && !dst[2] &&
         dst[6] == blue);
  assert(ac_graphics_publish(&g, 11, &red, 1, 1, 1, 3, 134, 134));
  assert(!ac_graphics_draw(&g, dst, 4, 3, 5, 0, 135));
  assert(!ac_graphics_publish(&g, 11, &red, 1, 1, 1, 4, 136, 136));
  assert(ac_graphics_surface(&g, 1, 137));
  assert(!ac_graphics_publish(&g, 11, &red, 1, 1, 1, 5, 136, 138));
  assert(!ac_graphics_draw(&g, dst, 4, 3, 5, 1, 139));
  assert(ac_graphics_publish(&g, 11, &red, 1, 1, 1, 6, 140, 140));
  assert(ac_graphics_visible(&g, 11, 0) && ac_graphics_tick(&g, 141));
  assert(ac_graphics_visible(&g, 11, 1));
  assert(!ac_graphics_publish(&g, 11, &red, 1, 1, 1, 7, 141, 142));
  assert(ac_graphics_publish(&g, 11, &red, 1, 1, 1, 8, 143, 143));
  assert(ac_graphics_draw(&g, dst, 4, 3, 5, 1, 142) == -1);
  assert(!ac_graphics_publish(&g, 11, &red, 1, 1, 1, 9, 143, 144));
  assert(!ac_graphics_publish(&g, 11, &red, 1, 1, 1, 10, 150, 145));
  assert(!ac_graphics_publish(&g, 11, &red, 2, 1, 1, 11, 146, 146));
  assert(ac_graphics_draw(&g, dst, 4, 3, 3, 1, 147) == -1);
  assert(ac_graphics_unregister(&g, 11) && !ac_graphics_unregister(&g, 11));
  assert(ac_graphics_unregister(&g, 4));
  a.hz = 0;
  assert(!ac_graphics_register(&g, a));
  a.hz = 60;
  a.width = 0;
  assert(!ac_graphics_register(&g, a));
  a.width = 4;
  a.x = -1;
  a.y = -1;
  a.height = 4;
  for (unsigned i = AC_GRAPHICS_CAPACITY; i; --i) {
    a.id = i;
    assert(ac_graphics_register(&g, a));
  }
  a.id = 99;
  assert(!ac_graphics_register(&g, a));
  for (unsigned i = 0; i < g.count; ++i)
    assert(g.items[i].config.id == i + 1);
  uint32_t grid[] = {1,           2,           3, 0xff000004u, 0xff000005u, 6,
                     0xff000007u, 0xff000008u, 9};
  assert(ac_graphics_publish(&g, 2, grid, 2, 2, 3, 1, 150, 150));
  memset(dst, 0, sizeof(dst));
  assert(ac_graphics_draw(&g, dst, 4, 3, 5, 1, 150) == 1);
  assert(dst[0] == 0 && dst[5] == grid[3] && dst[6] == grid[4] && dst[13] == 0);
  assert(ac_graphics_unregister(&g, 2) &&
         !ac_graphics_draw(&g, dst, 4, 3, 5, 1, 151));
  assert(ac_graphics_surface(&g, 0, 155) && ac_graphics_surface(&g, 1, 159));
  assert(ac_graphics_register(&g, a));
  assert(!ac_graphics_publish(&g, a.id, &red, 1, 1, 1, 1, 158, 160));
  assert(ac_graphics_publish(&g, a.id, &red, 1, 1, 1, 2, 160, 160));
  assert(!ac_graphics_publish(&g, a.id, &blue, 1, 1, 1, 3, 0, 161));
  assert(!ac_graphics_draw(&g, dst, 4, 3, 5, 1, 162));
  for (unsigned hz = 15; hz <= 240; hz *= 2) {
    memset(&g, 0, sizeof(g));
    a.hz = hz;
    assert(ac_graphics_register(&g, a));
    for (unsigned i = 0; i < hz * 60; ++i) {
      uint64_t now = 1000 + i * 1000 / hz;
      assert(ac_graphics_publish(&g, a.id, &red, 1, 1, 1, i + 1, now, now));
      assert(!ac_graphics_publish(&g, a.id, &red, 1, 1, 1, i + 1, now, now));
    }
    memset(dst, 0, sizeof(dst));
    uint64_t when = g.clock_ms;
    assert(ac_graphics_draw(&g, dst, 4, 3, 5, 1, when) == 1);
    assert(!ac_graphics_publish(&g, a.id, &blue, 1, 1, 1, 999999, when, when));
    assert(g.items[0].seen == 999999 && g.items[0].sequence == hz * 60);
    assert(ac_graphics_current(&g, when + 34));
    assert(!ac_graphics_current(&g, when + 35));
  }
  return 0;
}
