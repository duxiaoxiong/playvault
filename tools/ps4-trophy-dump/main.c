/*
 * playvault trophy dump — read-only PS4 trophy state extractor.
 *
 * PS4 unlock states live in a per-title PFS container
 * (/user/home/<uid>/trophy/data/<NPWR>/trophy.img) sealed with a console bound
 * key. This payload derives the volume key through /dev/pfsmgr, mounts a
 * temporary copy of the container with libSceFsInternalForVsh and copies the
 * plaintext TRPTITLE.DAT out to /data/playvault_trophy/<NPWR>/.
 *
 * Nothing on the console is modified: the source image is only opened
 * read-only, the temporary copy and mount point are removed on exit, and the
 * process credentials are restored before returning.
 *
 * Output (/data/playvault_trophy/manifest.json, written last and atomically):
 *   {"format":1,"finished_at":<epoch>,
 *    "titles":[{"np_comm_id":"NPWR00000_00","uid_hex":"00000000","ok":true,
 *               "cached":false,"src_mtime":<epoch>,"src_size":<bytes>,
 *               "state_size":<bytes>,"error":""}]}
 *
 * Send the built ELF to the console payload loader (elfldr, TCP 9021).
 */

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include <ps5/kernel.h>

#define PFS_DECRYPT_KEK_CMD 0xc0845302UL
#define SAVE_TOOL_AUTHID    0x4800000000000010ULL
#define SEALEDKEY_LEN       0x60
#define UNSEALED_KEY_LEN    0x20
#define IOCTL_BUF_ALLOC     0x200

#define DUMP_ROOT           "/data/playvault_trophy"
#define DUMP_MNT_DIR        DUMP_ROOT "/mnt"
#define DUMP_TMP_IMG        DUMP_ROOT "/trophy.img"
#define DUMP_MANIFEST       DUMP_ROOT "/manifest.json"
#define DUMP_MANIFEST_TMP   DUMP_ROOT "/manifest.json.tmp"

#define STATE_FILE          "TRPTITLE.DAT"
#define STATE_META          "source.meta"
#define MAX_STATE_BYTES     (4U * 1024U * 1024U)
#define MAX_TARGETS         256

typedef struct {
    uint8_t reserved;
    char *budgetid;
    uint8_t pad[64];
} MountOpt;

typedef struct {
    uint8_t dummy;
    uint8_t pad[64];
} UmountOpt;

int sceFsInitMountTrophyDataOpt(MountOpt *opt);
int sceFsMountTrophyData(MountOpt *opt, const char *volumePath, const char *mountPath, uint8_t *decryptedSealedKey);
int sceFsInitUmountTrophyDataOpt(UmountOpt *opt);
int sceFsUmountTrophyData(UmountOpt *opt, const char *mountPath, int handle, int ignoreErrors);

typedef struct {
    char uid_hex[16];
    char np_id[16];
    int ok;
    int cached;
    long long src_mtime;
    long long src_size;
    long long state_size;
    char error[64];
} trophy_result_t;

static int is_uid_hex(const char *name) {
    if (!name || strlen(name) != 8) {
        return 0;
    }
    for (int i = 0; i < 8; i++) {
        if (!isxdigit((unsigned char)name[i])) {
            return 0;
        }
    }
    return 1;
}

static int is_npwr_dir(const char *name) {
    if (!name || strlen(name) != 12 || strncmp(name, "NPWR", 4) != 0 || name[9] != '_') {
        return 0;
    }
    for (int i = 4; i < 9; i++) {
        if (!isdigit((unsigned char)name[i])) {
            return 0;
        }
    }
    return isdigit((unsigned char)name[10]) && isdigit((unsigned char)name[11]);
}

static ssize_t read_exact(int fd, uint8_t *dst, size_t len) {
    size_t got = 0;
    while (got < len) {
        ssize_t n = read(fd, dst + got, len - got);
        if (n < 0) {
            if (errno == EINTR) {
                continue;
            }
            return -1;
        }
        if (n == 0) {
            break;
        }
        got += (size_t)n;
    }
    return (ssize_t)got;
}

static int copy_range(int sfd, int dfd, uint64_t limit, uint64_t *copied) {
    uint8_t *buf = malloc(65536);
    if (!buf) {
        return -1;
    }
    int rc = 0;
    while (*copied < limit) {
        size_t want = 65536;
        if (limit - *copied < want) {
            want = (size_t)(limit - *copied);
        }
        ssize_t nr = read(sfd, buf, want);
        if (nr < 0) {
            if (errno == EINTR) {
                continue;
            }
            rc = -1;
            break;
        }
        if (nr == 0) {
            break;
        }
        ssize_t off = 0;
        while (off < nr) {
            ssize_t nw = write(dfd, buf + off, (size_t)(nr - off));
            if (nw < 0) {
                if (errno == EINTR) {
                    continue;
                }
                rc = -1;
                break;
            }
            off += nw;
        }
        if (rc < 0) {
            break;
        }
        *copied += (uint64_t)nr;
    }
    free(buf);
    return rc;
}

static int copy_file(const char *src_path, const char *dst_path, uint64_t *copied) {
    *copied = 0;
    int sfd = open(src_path, O_RDONLY);
    if (sfd < 0) {
        return -1;
    }
    int dfd = open(dst_path, O_CREAT | O_TRUNC | O_WRONLY, 0644);
    if (dfd < 0) {
        close(sfd);
        return -1;
    }
    int rc = copy_range(sfd, dfd, UINT64_MAX, copied);
    close(dfd);
    close(sfd);
    return rc;
}

static int mkdir_p(const char *path) {
    char tmp[512];
    size_t len = strlen(path);
    if (len == 0 || len >= sizeof(tmp)) {
        return -1;
    }
    snprintf(tmp, sizeof(tmp), "%s", path);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(tmp, 0777) != 0 && errno != EEXIST) {
                return -1;
            }
            *p = '/';
        }
    }
    if (mkdir(tmp, 0777) != 0 && errno != EEXIST) {
        return -1;
    }
    return 0;
}

static int read_meta(const char *np_dir, long long *src_mtime, long long *src_size) {
    char path[512];
    snprintf(path, sizeof(path), "%s/%s", np_dir, STATE_META);
    FILE *fp = fopen(path, "rb");
    if (!fp) {
        return -1;
    }
    long long mtime = 0;
    long long size = 0;
    int read = fscanf(fp, "%lld %lld", &mtime, &size);
    fclose(fp);
    if (read != 2) {
        return -1;
    }
    *src_mtime = mtime;
    *src_size = size;
    return 0;
}

static void write_meta(const char *np_dir, long long src_mtime, long long src_size) {
    char path[512];
    snprintf(path, sizeof(path), "%s/%s", np_dir, STATE_META);
    FILE *fp = fopen(path, "wb");
    if (!fp) {
        return;
    }
    fprintf(fp, "%lld %lld\n", src_mtime, src_size);
    fclose(fp);
}

static int unseal_trophy_key(int pfsmgr_fd, const char *uid_hex, const char *np_id, uint8_t out[UNSEALED_KEY_LEN]) {
    char key_path[512];
    snprintf(key_path, sizeof(key_path), "/user/home/%s/trophy/data/%s/sealedkey", uid_hex, np_id);
    int kfd = open(key_path, O_RDONLY);
    if (kfd < 0) {
        return -1;
    }
    uint8_t *buf = calloc(1, IOCTL_BUF_ALLOC);
    if (!buf) {
        close(kfd);
        return -1;
    }
    ssize_t got = read_exact(kfd, buf, SEALEDKEY_LEN);
    close(kfd);
    if (got != SEALEDKEY_LEN || memcmp(buf, "pfsSKKey", 8) != 0) {
        memset(buf, 0, IOCTL_BUF_ALLOC);
        free(buf);
        return -1;
    }
    memset(buf + SEALEDKEY_LEN, 0, IOCTL_BUF_ALLOC - SEALEDKEY_LEN);
    errno = 0;
    int rc = ioctl(pfsmgr_fd, PFS_DECRYPT_KEK_CMD, buf);
    uint32_t status = 0;
    memcpy(&status, buf + SEALEDKEY_LEN + UNSEALED_KEY_LEN, sizeof(status));
    int non_zero = 0;
    for (int i = 0; i < UNSEALED_KEY_LEN; i++) {
        if (buf[SEALEDKEY_LEN + i] != 0) {
            non_zero = 1;
            break;
        }
    }
    int ok = (rc >= 0 && status == 0 && non_zero);
    if (ok) {
        memcpy(out, buf + SEALEDKEY_LEN, UNSEALED_KEY_LEN);
    }
    memset(buf, 0, IOCTL_BUF_ALLOC);
    free(buf);
    return ok ? 0 : -1;
}

static void unmount_trophy(int handle) {
    UmountOpt uopt;
    memset(&uopt, 0, sizeof(uopt));
    sceFsInitUmountTrophyDataOpt(&uopt);
    if (sceFsUmountTrophyData(&uopt, DUMP_MNT_DIR, handle, 0) < 0) {
        memset(&uopt, 0, sizeof(uopt));
        sceFsInitUmountTrophyDataOpt(&uopt);
        sceFsUmountTrophyData(&uopt, DUMP_MNT_DIR, handle, 1);
    }
}

static void set_error(trophy_result_t *res, const char *error) {
    snprintf(res->error, sizeof(res->error), "%s", error);
    res->ok = 0;
}

static void process_target(int pfsmgr_fd, trophy_result_t *res) {
    char src_img[512];
    snprintf(src_img, sizeof(src_img), "/user/home/%s/trophy/data/%s/trophy.img", res->uid_hex, res->np_id);

    struct stat img_st;
    if (stat(src_img, &img_st) != 0 || !S_ISREG(img_st.st_mode)) {
        set_error(res, "no_trophy_img");
        return;
    }
    res->src_mtime = (long long)img_st.st_mtime;
    res->src_size = (long long)img_st.st_size;

    char np_dir[512];
    snprintf(np_dir, sizeof(np_dir), "%s/%s", DUMP_ROOT, res->np_id);
    if (mkdir_p(np_dir) != 0) {
        set_error(res, "mkdir_dump");
        return;
    }

    char state_path[512];
    snprintf(state_path, sizeof(state_path), "%s/%s", np_dir, STATE_FILE);

    struct stat dump_st;
    long long cached_mtime = 0;
    long long cached_size = 0;
    if (stat(state_path, &dump_st) == 0 && S_ISREG(dump_st.st_mode) &&
        read_meta(np_dir, &cached_mtime, &cached_size) == 0 &&
        cached_mtime == res->src_mtime && cached_size == res->src_size) {
        res->ok = 1;
        res->cached = 1;
        res->state_size = (long long)dump_st.st_size;
        return;
    }

    uint8_t key[UNSEALED_KEY_LEN];
    memset(key, 0, sizeof(key));
    if (unseal_trophy_key(pfsmgr_fd, res->uid_hex, res->np_id, key) != 0) {
        memset(key, 0, sizeof(key));
        set_error(res, "unseal_failed");
        return;
    }

    mkdir_p(DUMP_MNT_DIR);
    unlink(DUMP_TMP_IMG);
    uint64_t copied = 0;
    if (copy_file(src_img, DUMP_TMP_IMG, &copied) != 0 || copied == 0) {
        memset(key, 0, sizeof(key));
        unlink(DUMP_TMP_IMG);
        set_error(res, "copy_failed");
        return;
    }

    MountOpt mopt;
    memset(&mopt, 0, sizeof(mopt));
    sceFsInitMountTrophyDataOpt(&mopt);
    mopt.budgetid = "system";
    errno = 0;
    signal(SIGPIPE, SIG_DFL);
    int handle = sceFsMountTrophyData(&mopt, DUMP_TMP_IMG, DUMP_MNT_DIR, key);
    signal(SIGPIPE, SIG_IGN);
    memset(key, 0, sizeof(key));

    if (handle < 0) {
        unlink(DUMP_TMP_IMG);
        set_error(res, "mount_failed");
        return;
    }

    char mounted_state[512];
    snprintf(mounted_state, sizeof(mounted_state), "%s/%s", DUMP_MNT_DIR, STATE_FILE);
    char tmp_state[512];
    snprintf(tmp_state, sizeof(tmp_state), "%s.tmp", state_path);
    uint64_t state_bytes = 0;
    int copy_rc = copy_file(mounted_state, tmp_state, &state_bytes);
    unmount_trophy(handle);
    unlink(DUMP_TMP_IMG);

    if (copy_rc != 0 || state_bytes == 0 || state_bytes > MAX_STATE_BYTES) {
        unlink(tmp_state);
        set_error(res, "state_unreadable");
        return;
    }
    if (rename(tmp_state, state_path) != 0) {
        unlink(tmp_state);
        set_error(res, "state_write_failed");
        return;
    }
    write_meta(np_dir, res->src_mtime, res->src_size);
    res->ok = 1;
    res->state_size = (long long)state_bytes;
}

static void json_escape(const char *s, char *out, size_t out_len) {
    size_t oi = 0;
    for (const unsigned char *p = (const unsigned char *)s; *p && oi + 7 < out_len; p++) {
        if (*p == '"' || *p == '\\') {
            out[oi++] = '\\';
            out[oi++] = (char)*p;
        } else if (*p < 0x20) {
            oi += (size_t)snprintf(out + oi, out_len - oi, "\\u%04x", (unsigned)*p);
        } else {
            out[oi++] = (char)*p;
        }
    }
    out[oi] = '\0';
}

static int write_manifest(const trophy_result_t *results, size_t count) {
    FILE *fp = fopen(DUMP_MANIFEST_TMP, "wb");
    if (!fp) {
        return -1;
    }
    fprintf(fp, "{\"format\":1,\"finished_at\":%lld,\"titles\":[", (long long)time(NULL));
    for (size_t i = 0; i < count; i++) {
        char err[128];
        json_escape(results[i].error, err, sizeof(err));
        fprintf(fp,
                "%s{\"np_comm_id\":\"%s\",\"uid_hex\":\"%s\",\"ok\":%s,\"cached\":%s,"
                "\"src_mtime\":%lld,\"src_size\":%lld,\"state_size\":%lld,\"error\":\"%s\"}",
                i ? "," : "", results[i].np_id, results[i].uid_hex,
                results[i].ok ? "true" : "false", results[i].cached ? "true" : "false",
                results[i].src_mtime, results[i].src_size, results[i].state_size, err);
    }
    fprintf(fp, "]}\n");
    if (fclose(fp) != 0) {
        unlink(DUMP_MANIFEST_TMP);
        return -1;
    }
    if (rename(DUMP_MANIFEST_TMP, DUMP_MANIFEST) != 0) {
        unlink(DUMP_MANIFEST_TMP);
        return -1;
    }
    return 0;
}

int main(void) {
    pid_t me = getpid();
    uint64_t orig_authid = kernel_get_ucred_authid(me);
    uint8_t orig_caps[16];
    memset(orig_caps, 0, sizeof(orig_caps));
    int got_caps = (kernel_get_ucred_caps(me, orig_caps) == 0);

    uint8_t elevated_caps[16];
    memcpy(elevated_caps, orig_caps, sizeof(elevated_caps));
    elevated_caps[7] |= 0x40;
    int set_caps_rc = got_caps ? kernel_set_ucred_caps(me, elevated_caps) : -1;
    int set_authid_rc = kernel_set_ucred_authid(me, SAVE_TOOL_AUTHID);
    signal(SIGPIPE, SIG_IGN);

    if (mkdir_p(DUMP_ROOT) != 0) {
        goto restore;
    }
    unlink(DUMP_MANIFEST_TMP);

    static trophy_result_t results[MAX_TARGETS];
    size_t count = 0;

    DIR *home = opendir("/user/home");
    if (home) {
        struct dirent *u_ent;
        while ((u_ent = readdir(home)) != NULL && count < MAX_TARGETS) {
            if (!is_uid_hex(u_ent->d_name)) {
                continue;
            }
            char data_dir[256];
            snprintf(data_dir, sizeof(data_dir), "/user/home/%s/trophy/data", u_ent->d_name);
            DIR *tdata = opendir(data_dir);
            if (!tdata) {
                continue;
            }
            struct dirent *t_ent;
            while ((t_ent = readdir(tdata)) != NULL && count < MAX_TARGETS) {
                if (!is_npwr_dir(t_ent->d_name)) {
                    continue;
                }
                memset(&results[count], 0, sizeof(results[count]));
                snprintf(results[count].uid_hex, sizeof(results[count].uid_hex), "%s", u_ent->d_name);
                snprintf(results[count].np_id, sizeof(results[count].np_id), "%s", t_ent->d_name);
                count++;
            }
            closedir(tdata);
        }
        closedir(home);
    }

    int pfsmgr_fd = open("/dev/pfsmgr", O_RDWR);
    for (size_t i = 0; i < count; i++) {
        if (pfsmgr_fd < 0) {
            set_error(&results[i], "pfsmgr_unavailable");
            continue;
        }
        process_target(pfsmgr_fd, &results[i]);
    }
    if (pfsmgr_fd >= 0) {
        close(pfsmgr_fd);
    }

    write_manifest(results, count);

    rmdir(DUMP_MNT_DIR);

restore:
    if (got_caps && set_caps_rc == 0) {
        kernel_set_ucred_caps(me, orig_caps);
    }
    if (set_authid_rc == 0) {
        kernel_set_ucred_authid(me, orig_authid);
    }
    return 0;
}
