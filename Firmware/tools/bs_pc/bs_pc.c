/*
 * PC test program for the board's bowel-sound classifier (src/bs_classify.c).
 *
 * Runs exactly the firmware's C code on device WAV files (16 kHz, 16-bit,
 * stereo: left ambient, right body) and writes the events in the same CSV
 * layout as classify_bs.py, so the two can be compared with compare.py.
 *
 * Build (from this folder):
 *     gcc -O2 -o bs_pc bs_pc.c ../../src/bs_classify.c -I../../src -lm
 * (Windows: the same with MinGW gcc, or: cl /O2 bs_pc.c ..\..\src\bs_classify.c /I..\..\src)
 *
 * Run:
 *     ./bs_pc data/rec0048.wav                 -> rec0048_bs_events_c.csv
 *     ./bs_pc data/rec0048.wav data/rec0049.wav --out results
 */

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bs_classify.h"

struct wav {
    int channels;
    int rate;
    int bits;
    long frames;
    int16_t *data;          /* interleaved */
};

static uint32_t rd32(const unsigned char *p)
{
    return p[0] | (p[1] << 8) | (p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint16_t rd16(const unsigned char *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

static int wav_read(const char *path, struct wav *w)
{
    FILE *f = fopen(path, "rb");
    unsigned char h[12], ch[8], fmt[16];
    int have_fmt = 0;

    memset(w, 0, sizeof(*w));
    if (!f) {
        perror(path);
        return -1;
    }
    if (fread(h, 1, 12, f) != 12 || memcmp(h, "RIFF", 4) || memcmp(h + 8, "WAVE", 4)) {
        fprintf(stderr, "%s: not a WAV file\n", path);
        fclose(f);
        return -1;
    }
    while (fread(ch, 1, 8, f) == 8) {
        uint32_t len = rd32(ch + 4);

        if (!memcmp(ch, "fmt ", 4)) {
            if (len < 16 || fread(fmt, 1, 16, f) != 16) {
                break;
            }
            w->channels = rd16(fmt + 2);
            w->rate = (int)rd32(fmt + 4);
            w->bits = rd16(fmt + 14);
            have_fmt = 1;
            fseek(f, (long)(len - 16 + (len & 1)), SEEK_CUR);
        } else if (!memcmp(ch, "data", 4)) {
            if (!have_fmt || w->bits != 16 || w->channels < 1 || w->channels > 2) {
                fprintf(stderr, "%s: need 16-bit mono or stereo PCM\n", path);
                break;
            }
            /* a recording cut short by a reset may claim more data than
             * the file has: read what is there */
            w->data = malloc(len ? len : 1);
            size_t got = fread(w->data, 1, len, f);

            w->frames = (long)(got / (2u * (unsigned)w->channels));
            fclose(f);
            return 0;
        } else {
            fseek(f, (long)(len + (len & 1)), SEEK_CUR);
        }
    }
    fclose(f);
    if (!w->data) {
        fprintf(stderr, "%s: no audio data\n", path);
    }
    return -1;
}

struct ctx {
    FILE *csv;
    int counts[BS_TYPE_COUNT];
    int kept, rej[4];
};

static void fmt_f(char *out, size_t n, float v)
{
    if (isnan(v)) {
        snprintf(out, n, "nan");
    } else if (isinf(v)) {
        snprintf(out, n, v < 0 ? "-inf" : "inf");
    } else {
        snprintf(out, n, "%.3f", v);
    }
}

static void on_event(const struct bs_event *ev, void *user)
{
    struct ctx *c = user;
    char f0[24], hd[24], pk[24], af[24];

    fmt_f(f0, sizeof(f0), ev->f0_hz);
    fmt_f(hd, sizeof(hd), ev->harmonic_db);
    fmt_f(pk, sizeof(pk), ev->peak_db);
    fmt_f(af, sizeof(af), ev->ambient_frac);
    fprintf(c->csv, "%.3f,%.3f,%.3f,%u,%s,%s,%s,%s,%s,nan,%s\n",
            ev->start_ms / 1000.0, (ev->start_ms + ev->duration_ms) / 1000.0,
            ev->duration_ms / 1000.0, ev->n_pulses,
            ev->type == BS_TYPE_NONE ? "" : bs_type_name(ev->type),
            f0, hd, pk, af, bs_reject_name(ev->reject));
    if (ev->reject == BS_KEPT) {
        c->kept++;
        c->counts[ev->type]++;
    } else if (ev->reject < 4) {
        c->rej[ev->reject]++;
    }
}

int main(int argc, char **argv)
{
    const char *out = ".";
    struct bs_params p;

    bs_default_params(&p);
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--out") && i + 1 < argc) {
            out = argv[++i];
        }
    }
    if (argc < 2) {
        fprintf(stderr, "usage: %s recording.wav [...] [--out folder]\n", argv[0]);
        return 1;
    }

    printf("%-30s %5s %5s %5s  %6s %6s %6s %6s %6s %6s  rej amb/click/long\n",
           "recording", "min", "BS", "/min", "SB", "MB", "CRS", "HS", "CS", "UNC");
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--out")) {
            i++;
            continue;
        }
        struct wav w;

        if (wav_read(argv[i], &w)) {
            continue;
        }
        if (w.rate != BS_SAMPLE_RATE) {
            fprintf(stderr, "%s: %d Hz; the board works at 16000 Hz (resample first)\n",
                    argv[i], w.rate);
            free(w.data);
            continue;
        }

        /* <out>/<name>_bs_events_c.csv */
        const char *base = strrchr(argv[i], '/');
        const char *b2 = strrchr(argv[i], '\\');

        base = (b2 && (!base || b2 > base)) ? b2 + 1 : (base ? base + 1 : argv[i]);
        char name[512], path[1024];

        snprintf(name, sizeof(name), "%s", base);
        char *dot = strrchr(name, '.');

        if (dot) {
            *dot = 0;
        }
        snprintf(path, sizeof(path), "%s/%s_bs_events_c.csv", out, name);

        struct ctx c = { 0 };

        c.csv = fopen(path, "w");
        if (!c.csv) {
            perror(path);
            free(w.data);
            continue;
        }
        fprintf(c.csv, "start_s,end_s,duration_s,n_pulses,type,f0_hz,harmonic_db,peak_db,"
                       "ambient_frac,model_peak,rejected\n");

        p.use_ambient = w.channels == 2;
        bs_reset(&p, on_event, &c);

        /* feed like the firmware: 960-frame blocks of [ambient, body] */
        int16_t blk[2 * 960];

        for (long pos = 0; pos < w.frames; pos += 960) {
            long n = w.frames - pos < 960 ? w.frames - pos : 960;

            for (long k = 0; k < n; k++) {
                if (w.channels == 2) {
                    blk[2 * k] = w.data[2 * (pos + k)];
                    blk[2 * k + 1] = w.data[2 * (pos + k) + 1];
                } else {
                    blk[2 * k] = 0;
                    blk[2 * k + 1] = w.data[pos + k];
                }
            }
            bs_process(blk, (size_t)n);
        }
        bs_flush();
        fclose(c.csv);

        double minutes = (w.frames / 40 - (long)(p.skip_start_s * BS_FPS)) / (double)BS_FPS / 60.0;

        printf("%-30.30s %5.1f %5d %5.1f ", name, minutes, c.kept, minutes > 0 ? c.kept / minutes : 0.0);
        for (int t = 0; t < BS_TYPE_COUNT; t++) {
            printf(" %3d(%2.0f%%)", c.counts[t], c.kept ? 100.0 * c.counts[t] / c.kept : 0.0);
        }
        printf("  %d/%d/%d\n", c.rej[1], c.rej[2], c.rej[3]);
        free(w.data);
    }
    return 0;
}
