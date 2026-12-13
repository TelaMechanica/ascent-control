#pragma once
// Receiver-side encoder. The existing UART owner schedules complete lines.
#include <arpa/inet.h>
#include <ifaddrs.h>
#include <stdio.h>
#include <string.h>
#include "max_idle/NicWire.h"

#define PANEL_NETWORK_LINE 96
struct panel_address {
    char name[16];
    char address[INET6_ADDRSTRLEN];
};
struct panel_network {
    struct panel_address rows[64];
    unsigned count;
    uint16_t epoch;
};

static inline unsigned panel_finish_line(char *out, int n) {
    if (n <= 0 || n > PANEL_NETWORK_LINE - 5) return 0;
    unsigned crc = nic_crc(out, (unsigned)n);
    return snprintf(out+n, 5, "*%02X\n", crc) == 4 ? (unsigned)n+4 : 0;
}

// Supply only an observed network name. No fields for credentials or keys.
// Flag 2 explicitly indicates a status-only provider.
static inline unsigned panel_wifi_line(char out[PANEL_NETWORK_LINE], char state,
                                       const uint8_t *ssid, size_t size) {
    static const char digits[] = "0123456789ABCDEF";
    if (!state || !strchr("ACTOI?", state) || size > 32 || (size && !ssid)) return 0;
    if ((state == 'A' || state == 'C') != (size != 0)) return 0;
    int n = snprintf(out, PANEL_NETWORK_LINE, "~W%c2,", state);
    if (n != 5) return 0;
    for (size_t i = 0; i < size; ++i) {
        out[n++] = digits[ssid[i] >> 4];
        out[n++] = digits[ssid[i] & 15];
    }
    out[n++] = ',';
    return panel_finish_line(out, n);
}

// Collect address rows without opening or writing the UART. Sort and deduplicate
// so a refresh does not shift the selection when kernel enumeration changes.
static inline int panel_collect(struct panel_network *net, const struct ifaddrs *it,
                                uint16_t epoch) {
    net->epoch = epoch;
    net->count = 0;
    for (; it; it = it->ifa_next) {
        if (!it->ifa_addr || !it->ifa_name) continue;
        const int family = it->ifa_addr->sa_family;
        if (family != AF_INET && family != AF_INET6) continue;
        const char *name = it->ifa_name;
        size_t length = strlen(name);
        if (!length || length >= sizeof(net->rows[0].name) ||
            strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.@") != length) continue;
        const void *addr = family == AF_INET ?
            (const void *)&((const struct sockaddr_in *)it->ifa_addr)->sin_addr :
            (const void *)&((const struct sockaddr_in6 *)it->ifa_addr)->sin6_addr;
        struct panel_address row = { {0}, {0} };
        memcpy(row.name, name, length);
        if (!inet_ntop(family, addr, row.address, sizeof(row.address))) continue;
        unsigned i = 0;
        while (i < net->count && memcmp(&net->rows[i], &row, sizeof(row)) < 0) ++i;
        if (i < net->count && !memcmp(&net->rows[i], &row, sizeof(row))) continue;
        if (net->count == 64) { net->count = 0; return 0; }
        memmove(&net->rows[i+1], &net->rows[i], (net->count-i)*sizeof(row));
        net->rows[i] = row;
        ++net->count;
    }
    return 1;
}

static inline unsigned panel_address_line(char out[PANEL_NETWORK_LINE],
                                          const struct panel_network *net, unsigned i) {
    if (net->count > 64 || i >= (net->count ? net->count : 1)) return 0;
    return panel_finish_line(out, snprintf(out, PANEL_NETWORK_LINE, "~N%04X,%02X,%02X,%s,%s",
        (unsigned)net->epoch, i, net->count, net->count ? net->rows[i].name : "",
        net->count ? net->rows[i].address : ""));
}
