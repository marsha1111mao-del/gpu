#define _POSIX_C_SOURCE 200809L
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <gbm.h>
#include <fcntl.h>
#include <inttypes.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

enum { SIDE = 128, PIXELS = SIDE * SIDE, MAX_LOOPS = 16, READBACK_SLOTS = 2 };

struct worker {
    int fd;
    struct gbm_device *gbm;
    EGLDisplay display;
    EGLContext context;
    GLuint program, vertex, fragment, input[2], output, fbo, vao;
    GLuint pack[READBACK_SLOTS];
    GLint bias_location;
    float input_a[PIXELS], input_b[PIXELS], reference[PIXELS], readback[4 * PIXELS];
    const char *renderer, *version;
};

struct phases {
    uint64_t reference, context, compile, upload, cleanup;
};

struct sample {
    uint64_t execute, readback, validate;
};

enum readback_mode { SERIAL, PIPELINE, FUSED };

struct pending_readback {
    GLsync fence;
    float bias;
};

static uint64_t now_ns(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) {
        perror("clock_gettime");
        exit(EXIT_FAILURE);
    }
    return (uint64_t)now.tv_sec * 1000000000 + now.tv_nsec;
}

static void require(bool ok, const char *operation)
{
    if (!ok) {
        fprintf(stderr, "EXPERIMENT_FAILURE %s gl=%x egl=%x\n",
                operation, glGetError(), eglGetError());
        exit(EXIT_FAILURE);
    }
}

static GLuint compile_shader(GLenum kind, const char *source)
{
    GLuint shader = glCreateShader(kind);
    GLint compiled = GL_FALSE;
    glShaderSource(shader, 1, &source, NULL);
    glCompileShader(shader);
    glGetShaderiv(shader, GL_COMPILE_STATUS, &compiled);
    require(compiled == GL_TRUE, "compile shader");
    return shader;
}

static GLuint texture(GLenum internal, GLenum format, const float *data)
{
    GLuint name;
    glGenTextures(1, &name);
    glBindTexture(GL_TEXTURE_2D, name);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    glTexImage2D(GL_TEXTURE_2D, 0, internal, SIDE, SIDE, 0, format, GL_FLOAT, data);
    return name;
}

static void initialize(struct worker *w, struct phases *phase, bool pipeline)
{
    static const char vertex[] =
        "#version 300 es\n"
        "void main(){vec2 p=vec2(float((gl_VertexID<<1)&2),float(gl_VertexID&2));"
        "gl_Position=vec4(p*2.0-1.0,0.0,1.0);}\n";
    static const char fragment[] =
        "#version 300 es\n"
        "precision highp float;precision highp int;"
        "uniform highp sampler2D a;uniform highp sampler2D b;uniform float bias;"
        "out vec4 result;void main(){ivec2 p=ivec2(gl_FragCoord.xy);"
        "float sum=0.0;for(int k=0;k<128;k++)"
        "sum+=texelFetch(a,ivec2(k,p.y),0).r*texelFetch(b,ivec2(p.x,k),0).r;"
        "result=vec4(sum+bias,0.0,0.0,1.0);}\n";
    const EGLint config_attrs[] = { EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_NONE };
    const EGLint context_attrs[] = { EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE };
    EGLConfig config;
    EGLint configs, major, minor;
    GLint linked = GL_FALSE;
    uint64_t start = now_ns();

    for (unsigned i = 0; i < PIXELS; ++i) {
        w->input_a[i] = ((int)((i * 17 + 3) % 101) - 50) / 97.f;
        w->input_b[i] = ((int)((i * 29 + 11) % 103) - 51) / 101.f;
    }
    for (unsigned y = 0; y < SIDE; ++y) {
        for (unsigned x = 0; x < SIDE; ++x) {
            float sum = 0;
            for (unsigned k = 0; k < SIDE; ++k)
                sum += w->input_a[y * SIDE + k] * w->input_b[k * SIDE + x];
            w->reference[y * SIDE + x] = sum;
        }
    }
    phase->reference = now_ns() - start;
    start = now_ns();
    w->fd = open("/dev/dri/renderD128", O_RDWR | O_CLOEXEC);
    require(w->fd >= 0, "open render node");
    w->gbm = gbm_create_device(w->fd);
    require(w->gbm != NULL, "create GBM device");
    PFNEGLGETPLATFORMDISPLAYEXTPROC get_display =
        (PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress("eglGetPlatformDisplayEXT");
    require(get_display != NULL, "get EGL platform extension");
    w->display = get_display(EGL_PLATFORM_GBM_MESA, w->gbm, NULL);
    require(eglInitialize(w->display, &major, &minor), "initialize EGL");
    require(eglBindAPI(EGL_OPENGL_ES_API), "bind OpenGL ES");
    require(eglChooseConfig(w->display, config_attrs, &config, 1, &configs) && configs > 0,
            "choose EGL config");
    w->context = eglCreateContext(w->display, config, EGL_NO_CONTEXT, context_attrs);
    require(w->context != EGL_NO_CONTEXT &&
            eglMakeCurrent(w->display, EGL_NO_SURFACE, EGL_NO_SURFACE, w->context),
            "make context current");
    w->renderer = (const char *)glGetString(GL_RENDERER);
    w->version = (const char *)glGetString(GL_VERSION);
    require(w->renderer && w->version && strstr(w->renderer, "Mali-G610") &&
            !strstr(w->renderer, "llvmpipe") && !strstr(w->renderer, "softpipe"),
            "verify Mali hardware renderer");
    phase->context = now_ns() - start;

    start = now_ns();
    w->vertex = compile_shader(GL_VERTEX_SHADER, vertex);
    w->fragment = compile_shader(GL_FRAGMENT_SHADER, fragment);
    w->program = glCreateProgram();
    glAttachShader(w->program, w->vertex);
    glAttachShader(w->program, w->fragment);
    glLinkProgram(w->program);
    glGetProgramiv(w->program, GL_LINK_STATUS, &linked);
    require(linked == GL_TRUE, "link program");
    glUseProgram(w->program);
    phase->compile = now_ns() - start;

    start = now_ns();
    w->input[0] = texture(GL_R32F, GL_RED, w->input_a);
    w->input[1] = texture(GL_R32F, GL_RED, w->input_b);
    w->output = texture(GL_RGBA32F, GL_RGBA, NULL);
    glGenFramebuffers(1, &w->fbo);
    glBindFramebuffer(GL_FRAMEBUFFER, w->fbo);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, w->output, 0);
    require(glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE,
            "complete framebuffer");
    glGenVertexArrays(1, &w->vao);
    glBindVertexArray(w->vao);
    glViewport(0, 0, SIDE, SIDE);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_2D, w->input[0]);
    glUniform1i(glGetUniformLocation(w->program, "a"), 0);
    glActiveTexture(GL_TEXTURE1);
    glBindTexture(GL_TEXTURE_2D, w->input[1]);
    glUniform1i(glGetUniformLocation(w->program, "b"), 1);
    w->bias_location = glGetUniformLocation(w->program, "bias");
    require(w->bias_location >= 0, "find bias uniform");
    if (pipeline) {
        glGenBuffers(READBACK_SLOTS, w->pack);
        for (unsigned i = 0; i < READBACK_SLOTS; ++i) {
            glBindBuffer(GL_PIXEL_PACK_BUFFER, w->pack[i]);
            glBufferData(GL_PIXEL_PACK_BUFFER, sizeof(w->readback), NULL, GL_STREAM_READ);
        }
        glBindBuffer(GL_PIXEL_PACK_BUFFER, 0);
    }
    glDisable(GL_DITHER);
    glFinish();
    require(glGetError() == GL_NO_ERROR, "upload inputs and configure output");
    phase->upload = now_ns() - start;
}

static uint64_t shutdown_worker(struct worker *w)
{
    uint64_t start = now_ns();
    glDeleteBuffers(READBACK_SLOTS, w->pack);
    glDeleteFramebuffers(1, &w->fbo);
    glDeleteTextures(1, &w->output);
    glDeleteTextures(2, w->input);
    glDeleteVertexArrays(1, &w->vao);
    glDeleteProgram(w->program);
    glDeleteShader(w->vertex);
    glDeleteShader(w->fragment);
    require(eglMakeCurrent(w->display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT) &&
            eglDestroyContext(w->display, w->context) && eglTerminate(w->display), "release EGL");
    gbm_device_destroy(w->gbm);
    require(close(w->fd) == 0, "close render node");
    return now_ns() - start;
}

static void draw(struct worker *w, float bias)
{
    glBindFramebuffer(GL_FRAMEBUFFER, w->fbo);
    glUniform1f(w->bias_location, bias);
    glClearColor(-123, -123, -123, -123);
    glClear(GL_COLOR_BUFFER_BIT);
    glDrawArrays(GL_TRIANGLES, 0, 3);
}

static void validate(const struct worker *w, const float *readback, float bias, double *max_error)
{
    for (unsigned i = 0; i < PIXELS; ++i) {
        const float *pixel = &readback[4 * i];
        float expected = w->reference[i] + bias;
        double error = fabs((double)pixel[0] - expected);
        if (!isfinite(pixel[0]) || error > 1e-4 + 5e-4 * fabs(expected) ||
            pixel[1] != 0 || pixel[2] != 0 || pixel[3] != 1) {
            fprintf(stderr, "EXPERIMENT_NUMERICAL_FAIL i=%u expected=%g actual=%g\n",
                    i, expected, pixel[0]);
            exit(EXIT_FAILURE);
        }
        if (error > *max_error)
            *max_error = error;
    }
}

static struct sample render(struct worker *w, float bias, double *max_error, bool wait_before_read)
{
    struct sample timing;
    uint64_t start = now_ns();
    draw(w, bias);
    if (wait_before_read)
        glFinish();
    timing.execute = now_ns() - start;
    require(glGetError() == GL_NO_ERROR, "render and wait");
    start = now_ns();
    glReadPixels(0, 0, SIDE, SIDE, GL_RGBA, GL_FLOAT, w->readback);
    timing.readback = now_ns() - start;
    require(glGetError() == GL_NO_ERROR, "read output");
    start = now_ns();
    validate(w, w->readback, bias, max_error);
    timing.validate = now_ns() - start;
    return timing;
}

static void drain_output(struct worker *w, unsigned index, struct pending_readback *pending,
                         struct sample *sample, double *max_error)
{
    uint64_t start = now_ns();
    GLenum status = glClientWaitSync(pending->fence, 0, 30000000000ull);
    require(status == GL_ALREADY_SIGNALED || status == GL_CONDITION_SATISFIED,
            "wait for pixel pack buffer");
    glDeleteSync(pending->fence);
    glBindBuffer(GL_PIXEL_PACK_BUFFER, w->pack[index]);
    const float *data = glMapBufferRange(GL_PIXEL_PACK_BUFFER, 0, sizeof(w->readback), GL_MAP_READ_BIT);
    require(data != NULL, "map pixel pack buffer");
    sample->readback += now_ns() - start;
    start = now_ns();
    validate(w, data, pending->bias, max_error);
    require(glUnmapBuffer(GL_PIXEL_PACK_BUFFER), "unmap pixel pack buffer");
    sample->validate = now_ns() - start;
}

static void render_pipeline(struct worker *w, unsigned loops, unsigned *sequence,
                            struct sample *samples, double *max_error)
{
    struct pending_readback pending[READBACK_SLOTS];
    unsigned retired = 0;
    for (unsigned i = 0; i < loops; ++i) {
        unsigned index = i % READBACK_SLOTS;
        if (i >= READBACK_SLOTS) {
            drain_output(w, index, &pending[index], &samples[retired], max_error);
            ++retired;
        }
        float bias = ((*sequence)++ % 997 + 1) * 0.001f;
        uint64_t start = now_ns();
        draw(w, bias);
        samples[i].execute = now_ns() - start;
        start = now_ns();
        glBindBuffer(GL_PIXEL_PACK_BUFFER, w->pack[index]);
        glReadPixels(0, 0, SIDE, SIDE, GL_RGBA, GL_FLOAT, NULL);
        pending[index] = (struct pending_readback){glFenceSync(GL_SYNC_GPU_COMMANDS_COMPLETE, 0), bias};
        require(pending[index].fence != NULL, "queue readback fence");
        glFlush();
        require(glGetError() == GL_NO_ERROR, "submit readback");
        samples[i].readback = now_ns() - start;
    }
    for (; retired < loops; ++retired) {
        unsigned index = retired % READBACK_SLOTS;
        drain_output(w, index, &pending[index], &samples[retired], max_error);
    }
    glBindBuffer(GL_PIXEL_PACK_BUFFER, 0);
}

static int compare_u64(const void *left, const void *right)
{
    uint64_t a = *(const uint64_t *)left, b = *(const uint64_t *)right;
    return (a > b) - (a < b);
}

static double ms(uint64_t ns)
{
    return ns / 1e6;
}

static void request(struct worker *w, struct phases *phase, unsigned loops,
                    unsigned *sequence, bool resident, enum readback_mode mode, uint64_t total_start)
{
    struct sample samples[MAX_LOOPS], sum = {0};
    uint64_t duration[MAX_LOOPS];
    double max_error = 0;
    printf("EXPERIMENT_DEVICE=%s version=%s\n", w->renderer, w->version);
    puts("ML_TIMING_START");
    uint64_t start = now_ns();
    if (mode == PIPELINE)
        render_pipeline(w, loops, sequence, samples, &max_error);
    else {
        for (unsigned i = 0; i < loops; ++i) {
            float bias = ((*sequence)++ % 997 + 1) * 0.001f;
            samples[i] = render(w, bias, &max_error, mode == SERIAL);
        }
    }
    uint64_t window = now_ns() - start;
    for (unsigned i = 0; i < loops; ++i) {
        sum.execute += samples[i].execute;
        sum.readback += samples[i].readback;
        sum.validate += samples[i].validate;
        duration[i] = samples[i].execute + samples[i].readback;
    }
    puts("ML_TIMING_END");
    if (!resident)
        phase->cleanup = shutdown_worker(w);
    qsort(duration, loops, sizeof(duration[0]), compare_u64);
    printf("EXPERIMENT_RESULT={\"status\":\"PASS\",\"kernel\":\"gemm\",\"size\":128,"
           "\"channels\":1,\"width\":128,\"height\":128,\"batch\":1,\"warmup\":0,"
           "\"loops\":%u,\"checked_values\":%u,\"max_abs\":%.9g,"
           "\"mean_ms\":%.6f,\"median_ms\":%.6f,\"p95_ms\":%.6f,\"min_ms\":%.6f,\"max_ms\":%.6f,"
           "\"execute_ms_per_result\":%.6f,\"readback_ms_per_result\":%.6f,"
           "\"validate_ms_per_result\":%.6f,\"cpu_reference_ms\":%.6f,\"context_ms\":%.6f,"
           "\"compile_ms\":%.6f,\"upload_ms\":%.6f,\"cleanup_ms\":%.6f,"
           "\"measured_window_ms\":%.6f,\"total_ms\":%.6f,\"samples_ns\":[",
           loops, PIXELS * loops, max_error, ms(sum.execute + sum.readback) / loops,
           ms(duration[loops / 2]), ms(duration[(95 * loops + 99) / 100 - 1]),
           ms(duration[0]), ms(duration[loops - 1]), ms(sum.execute) / loops,
           ms(sum.readback) / loops, ms(sum.validate) / loops, ms(phase->reference),
           ms(phase->context), ms(phase->compile), ms(phase->upload), ms(phase->cleanup),
           ms(window), ms(now_ns() - total_start));
    for (unsigned i = 0; i < loops; ++i)
        printf("%s[%" PRIu64 ",%" PRIu64 ",%" PRIu64 "]", i ? "," : "",
               samples[i].execute, samples[i].readback, samples[i].validate);
    puts("]}");
    if (resident)
        puts("GPU_BURST_REQUEST_DONE=0");
}

static unsigned parse_loops(const char *line)
{
    if (!strcmp(line, "1") || !strcmp(line, "1\n"))
        return 1;
    if (!strcmp(line, "4") || !strcmp(line, "4\n"))
        return 4;
    if (!strcmp(line, "16") || !strcmp(line, "16\n"))
        return 16;
    fprintf(stderr, "EXPERIMENT_FAILURE invalid request loop count\n");
    exit(EXIT_FAILURE);
}

int main(int argc, char **argv)
{
    static struct worker worker;
    struct phases phase = {0};
    unsigned sequence = 0;
    char line[32];

    if (argc != 3 || (strcmp(argv[1], "control") && strcmp(argv[1], "resident") &&
                      strcmp(argv[1], "pipeline") && strcmp(argv[1], "fused"))) {
        fprintf(stderr, "usage: %s {control|resident|pipeline|fused} {1|4|16}\n", argv[0]);
        return EXIT_FAILURE;
    }
    enum readback_mode mode = !strcmp(argv[1], "pipeline") ? PIPELINE :
                              !strcmp(argv[1], "fused") ? FUSED : SERIAL;
    bool resident = strcmp(argv[1], "control") != 0;
    unsigned loops = parse_loops(argv[2]);
    setvbuf(stdout, NULL, _IOLBF, 0);
    uint64_t start = now_ns();
    initialize(&worker, &phase, mode == PIPELINE);
    request(&worker, &phase, loops, &sequence, resident, mode, start);
    if (!resident)
        return EXIT_SUCCESS;

    phase = (struct phases){0};
    while (fgets(line, sizeof(line), stdin)) {
        if (!strcmp(line, "quit\n")) {
            printf("GPU_BURST_CLEANUP_NS=%" PRIu64 "\n", shutdown_worker(&worker));
            return EXIT_SUCCESS;
        }
        request(&worker, &phase, parse_loops(line), &sequence, true, mode, now_ns());
    }
    shutdown_worker(&worker);
    return EXIT_FAILURE;
}
