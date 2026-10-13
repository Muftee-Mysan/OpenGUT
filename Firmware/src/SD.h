#ifndef SD_H
#define SD_H

#include <stddef.h>

#define SD_INIT_ERR_DISK_ACCESS (-1001)
#define SD_INIT_ERR_MOUNT       (-1002)
#define SD_INIT_ERR_STATVFS     (-1003)

/* Called once per matching file; name is relative to the card root. */
typedef void (*sd_list_cb_t)(const char *name, size_t size, void *context);

int SD_Init(void);
/* Lists files in directory (e.g. "/SD:" or "/SD:/REC") whose name ends in extension
 * (NULL = all); returns the count. A missing directory lists nothing. */
int SD_List_Files(const char *directory, const char *extension, sd_list_cb_t callback, void *context);
/* Creates directory if it does not exist yet. */
int SD_Make_Dir(const char *directory);
int SD_File_Size(const char *path, size_t *size);
int SD_Read_File(const char *path, char *buffer, size_t buffer_size);

#endif /* SD_H */
