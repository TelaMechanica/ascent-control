// Only the private local station socket and the two UART framing routines run.
// stdin and stdout are pipes connected to the simulated firmware.
#define main unused_ingress_main
#include "tracker_ingress.c"
#undef main
int main(void) {
    int station = open_station_socket();
    if (station < 0) return 1;
    struct pollfd fds[] = {{station, POLLIN, 0}, {STDIN_FILENO, POLLIN, 0}};
    if (write(STDERR_FILENO, "R", 1) != 1) return 2;
    while (poll(fds, 2, 10000) > 0) {
        if (fds[0].revents & POLLIN) read_station_reply(station, STDOUT_FILENO);
        if (fds[1].revents & POLLIN) read_panel(STDIN_FILENO, station);
        if (fds[1].revents & POLLHUP) return 0;
    }
    return 3;
}
