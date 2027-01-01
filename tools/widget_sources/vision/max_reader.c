/* Keep the optional display reader from introducing new mandatory libc
 * symbols into the shared owner. Compile this translation unit separately
 * with builtins disabled. An absent symbol disables only this layer. */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#pragma weak fstat
#pragma weak geteuid
#pragma weak lstat
#pragma weak memcmp
#pragma weak memset
#pragma weak mkstemp
#pragma weak pread
#pragma weak rename
#pragma weak snprintf
#pragma weak unlink

int visual_reader_supported(void) {
  return fstat && geteuid && lstat && memcmp && memset && mkstemp && pread &&
         rename && snprintf && unlink;
}

#include "surface.c"
