"""Shaders GLSL 3.30 (exécutés sur le GPU, ici la RTX 3080 via OpenGL)."""

VERT = """
#version 330
out vec2 uv;
void main() {
    vec2 p = vec2(float((gl_VertexID << 1) & 2), float(gl_VertexID & 2));
    uv = p;
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}
"""

# Image -> luminance demi-résolution (le filtrage bilinéaire moyenne 2x2 pixels)
LUMA = """
#version 330
uniform sampler2D src;
in vec2 uv;
out vec4 o;
void main() {
    float l = dot(texture(src, uv).rgb, vec3(0.299, 0.587, 0.114));
    o = vec4(l, 0.0, 0.0, 1.0);
}
"""

# Estimation de mouvement par blocs 8x8 (SAD) : une « cellule » = un bloc.
# Sortie : rg = déplacement (en UV) du contenu entre l'image précédente et l'actuelle,
#          b  = coût du meilleur appariement (confiance).
MOTION = """
#version 330
uniform sampler2D cur;
uniform sampler2D prev;
uniform int radius;
uniform int stride;
const int BLOCK = 8;
in vec2 uv;
out vec4 o;
void main() {
    ivec2 size = textureSize(cur, 0);
    ivec2 org = ivec2(gl_FragCoord.xy) * BLOCK;
    float n = float((BLOCK / stride) * (BLOCK / stride));
    float best = 1e9;
    ivec2 bd = ivec2(0);
    for (int dy = -radius; dy <= radius; dy++) {
        for (int dx = -radius; dx <= radius; dx++) {
            float sad = 0.0;
            for (int y = 0; y < BLOCK; y += stride) {
                for (int x = 0; x < BLOCK; x += stride) {
                    ivec2 p = org + ivec2(x, y);
                    float a = texelFetch(cur, clamp(p, ivec2(0), size - 1), 0).r;
                    float b = texelFetch(prev, clamp(p - ivec2(dx, dy), ivec2(0), size - 1), 0).r;
                    sad += abs(a - b);
                }
            }
            sad = sad / n + 0.0015 * length(vec2(dx, dy));   // préfère le mouvement faible
            if (sad < best) { best = sad; bd = ivec2(dx, dy); }
        }
    }
    o = vec4(vec2(bd) / vec2(size), best, 1.0);
}
"""

# Génération de l'image intermédiaire.
# mode 0 : image actuelle telle quelle | 1 : interpolation prev->cur | 2 : extrapolation de cur
WARP = """
#version 330
uniform sampler2D cur;
uniform sampler2D prev;
uniform sampler2D mv;
uniform int mode;
uniform float s;
in vec2 uv;
out vec4 o;
void main() {
    if (mode == 0) { o = vec4(texture(cur, uv).rgb, 1.0); return; }
    vec4 m = texture(mv, uv);
    float conf = 1.0 - smoothstep(0.03, 0.10, m.b);      // coût élevé => on n'ose pas déplacer
    vec2 d = m.rg * conf;
    if (mode == 1) {
        vec3 a = texture(prev, uv - d * s).rgb;
        vec3 b = texture(cur, uv + d * (1.0 - s)).rgb;
        o = vec4(mix(a, b, s), 1.0);
    } else {
        o = vec4(texture(cur, uv - d * s).rgb, 1.0);
    }
}
"""

# Passe finale : upscaling bicubique (Catmull-Rom) + netteté adaptative (CAS)
FINAL = """
#version 330
uniform sampler2D src;
uniform vec2 src_size;
uniform float sharpness;
uniform int bicubic;
in vec2 uv;
out vec4 o;

float cr(float x) {
    x = abs(x);
    if (x < 1.0) return 1.5 * x * x * x - 2.5 * x * x + 1.0;
    if (x < 2.0) return -0.5 * x * x * x + 2.5 * x * x - 4.0 * x + 2.0;
    return 0.0;
}
vec3 bic(vec2 t) {
    vec2 pos = t * src_size - 0.5;
    vec2 f = fract(pos);
    vec2 p0 = floor(pos);
    vec3 col = vec3(0.0);
    for (int j = -1; j <= 2; j++) {
        float wy = cr(float(j) - f.y);
        for (int i = -1; i <= 2; i++) {
            float wx = cr(float(i) - f.x);
            col += wx * wy * texture(src, (p0 + vec2(float(i), float(j)) + 0.5) / src_size).rgb;
        }
    }
    return clamp(col, 0.0, 1.0);
}
void main() {
    vec2 t = vec2(uv.x, 1.0 - uv.y);          // le framebuffer écran a son origine en bas
    vec3 e = (bicubic == 1) ? bic(t) : texture(src, t).rgb;
    if (sharpness > 0.0) {
        vec2 px = 1.0 / src_size;
        vec3 b = texture(src, t + vec2(0.0, -px.y)).rgb;
        vec3 d = texture(src, t + vec2(-px.x, 0.0)).rgb;
        vec3 f = texture(src, t + vec2(px.x, 0.0)).rgb;
        vec3 h = texture(src, t + vec2(0.0, px.y)).rgb;
        vec3 mn = min(min(min(b, d), min(e, f)), h);
        vec3 mx = max(max(max(b, d), max(e, f)), h);
        vec3 amp = sqrt(clamp(min(mn, 1.0 - mx) / max(mx, vec3(1e-4)), 0.0, 1.0));
        float peak = -1.0 / mix(8.0, 5.0, sharpness);
        vec3 w = amp * peak;
        e = clamp((e + (b + d + f + h) * w) / (1.0 + 4.0 * w), 0.0, 1.0);
    }
    o = vec4(e, 1.0);
}
"""
