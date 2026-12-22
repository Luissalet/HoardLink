// The light of the living map: smoked glass, and light only where something is being done (WebGL2).
// It knows nothing of apps: it paints panes {x, y, w, h, on, lum, red, tilt, near} and stretches of light {ax, ay, bx, by, ia, ib, wide, red}.
// Everything readable is in the page itself, so without WebGL the map loses the glass and nothing else.

const HEAD = '#version 300 es\nprecision highp float;\n';
const NOISE = 'float noise(vec2 p){vec3 q=fract(vec3(p.xyx)*.1031);q+=dot(q,q.yzx+33.33);return fract((q.x+q.y)*q.z);}\n';
const WALL_V = HEAD + 'in vec2 q;void main(){gl_Position=vec4(q*2.-1.,0.,1.);}';
const WALL_F = HEAD + NOISE + 'uniform vec2 res;uniform float day;out vec4 o;void main(){vec2 u=gl_FragCoord.xy/res;float v=smoothstep(1.15,.2,distance(u,vec2(.5,.62)));vec3 c=mix(vec3(.066,.066,.063)+v*.012,vec3(.800,.803,.795)+v*.015,day);c+=(noise(gl_FragCoord.xy)-.5)*.010;o=vec4(c,1.);}';
const PANE_V = HEAD + 'in vec2 q;in vec4 r;in vec4 s;in vec2 t;uniform vec2 res;out vec2 p;flat out vec2 z;out vec2 g;flat out vec4 a;flat out vec2 b;void main(){vec2 at=r.xy+q*r.zw;gl_Position=vec4(at.x/res.x*2.-1.,1.-at.y/res.y*2.,0.,1.);p=q*r.zw;z=r.zw;g=at;a=s;b=t;}';
const PANE_F = HEAD + NOISE + `in vec2 p;flat in vec2 z;in vec2 g;flat in vec4 a;flat in vec2 b;uniform vec2 res;uniform float day,dpr,look;out vec4 o;
float band(float u,float c,float w){float k=(u-c)/w;return exp(-k*k);}
// What the glass reflects: soft grey shapes across the street. Each pane hangs a little crooked, so the reflection breaks at the joints.
float street(vec2 at){float u=dot(at/res.x,vec2(.94,.46));return .85*band(u,.21,.055)+.42*band(u,.40,.10)+.7*band(u,.70,.045)+.5*band(u,1.02,.12);}
void main(){
  float on=a.x,lum=a.y,red=a.z,m=max(z.x,z.y);
  vec2 e=min(p,z-p);float corner=length(max(vec2(2.*dpr)-e,0.));float cover=1.-smoothstep(1.6*dpr,2.4*dpr,corner);
  float grain=noise(floor(gl_FragCoord.xy))-.5;
  vec3 off=mix(vec3(.098,.098,.095),vec3(.838,.841,.833),day),lit=mix(vec3(.129,.129,.126),vec3(.900,.903,.895),day);
  vec3 c=mix(off,lit,on);
  float sky=street(g+vec2(b.x*.085*res.x+look*res.x*.02*(1.+b.x),b.x*40.*dpr))*(1.-.55*p.y/z.y);
  c+=sky*mix(.012,.050,on)*(1.-.7*min(lum,1.))*mix(1.,1.6,day);
  // The lamp stands on the sill, a third of the way in.
  float far=m*mix(.95,.62,smoothstep(500.*dpr,1400.*dpr,m));vec2 d=(p-vec2(z.x*.34,z.y*1.03))/vec2(far,min(far,z.y*.95));      // the names, on top, stay out of the lamp
  float r=length(d*vec2(1.,1.12));
  float glow=.62*exp(-r*r*2.1)+.42*exp(-r*5.2)+.10;
  vec3 warm=mix(vec3(1.,.865,.655),vec3(1.,.44,.36),red);
  c+=mix(warm*glow*.50,(mix(vec3(1.,.965,.88),vec3(.93,.62,.55),red)-c)*glow*1.25,day)*lum;
  // The edge catches it: a thread of light on top, a shadow below.
  float top=1.-smoothstep(0.,1.4*dpr,abs(p.y-.8*dpr));c+=top*mix(.045,.105,on)*mix(1.,1.4,day)*(1.+lum*.9);
  c-=(1.-smoothstep(0.,2.*dpr,z.y-p.y))*.035;
  c+=b.y*mix(.020,-.020,day);
  c+=grain*.014;
  o=vec4(c,1.)*cover;
}`;
const LINE_V = HEAD + 'in vec2 q;in vec4 r;in vec4 s;uniform vec2 res;uniform float dpr;out vec2 at;flat out vec4 l;flat out vec4 a;void main(){float R=13.*dpr;vec2 lo=min(r.xy,r.zw)-R,hi=max(r.xy,r.zw)+R;at=mix(lo,hi,q);l=r;a=s;gl_Position=vec4(at.x/res.x*2.-1.,1.-at.y/res.y*2.,0.,1.);}';
const LINE_F = HEAD + `in vec2 at;flat in vec4 l;flat in vec4 a;uniform float dpr,day;out vec4 o;void main(){vec2 v=l.zw-l.xy;float t=clamp(dot(at-l.xy,v)/max(dot(v,v),1e-3),0.,1.);float d=distance(at,l.xy+v*t)/dpr;
float i=mix(a.x,a.y,t);float core=1.-smoothstep(a.z*.55,a.z*.55+1.,d);float glow=.30*exp(-d*d/11.)+.11*exp(-d/4.6);
vec3 c=mix(vec3(1.,.900,.725),vec3(.90,.42,.35),a.w);if(a.w>1.5)c=vec3(1.,.985,.95);if(day>.5)c=mix(vec3(.62,.42,.06),vec3(.70,.20,.13),clamp(a.w,0.,1.));float k=i*(core+glow*mix(1.,.55,day));o=vec4(c*k,k);}`;
const COPY_F = HEAD + 'uniform sampler2D tex;out vec4 o;void main(){o=texelFetch(tex,ivec2(gl_FragCoord.xy),0);}';

/** Fewer pixels when the pictures come late, and only if that helps: a slow screen gets all of them back. */
export class Pace {
  constructor() { this.res = 1; this.n = this.sum = this.was = 0; this.before = 1; this.done = false; }
  /** One more picture, `ms` after the last; true when `res` has changed. */
  add(ms) {
    if (this.done) return false; this.sum += ms; if (++this.n < 40 && (this.n < 6 || this.sum < 2500)) return false; const mean = this.sum / this.n, had = this.res; this.n = this.sum = 0;
    if (this.was && mean > this.was * .85) { this.res = this.before; this.done = true; } else if (mean > 22 && had > .5) { this.was = mean; this.before = had; this.res = Math.max(.5, had * .7); } else this.was = 0;
    return this.res !== had;
  }
}

export class Light {
  /** null when this browser has no WebGL2 (the page then paints its own plain light). */
  static on(canvas) { const gl = canvas.getContext('webgl2', { alpha: false, antialias: false, powerPreference: 'low-power', preserveDrawingBuffer: false }); return gl ? new Light(canvas, gl) : null; }

  constructor(canvas, gl) {
    this.canvas = canvas; this.gl = gl; this.lost = false; this.pace = new Pace(); this.#build();
    canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); this.lost = true; });
    canvas.addEventListener('webglcontextrestored', () => { this.lost = false; this.#build(); this.size = ''; this.onrestore?.(); });
  }

  #program(vs, fs) {
    const gl = this.gl, p = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(gl.getShaderInfoLog(s)); gl.attachShader(p, s); }
    gl.bindAttribLocation(p, 0, 'q'); gl.linkProgram(p); const u = {}; for (let i = 0, n = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS) || 0; i < n; i++) { const { name } = gl.getActiveUniform(p, i); u[name] = gl.getUniformLocation(p, name); }
    return { p, u };
  }

  #instanced(program, fields) {
    const gl = this.gl, vao = gl.createVertexArray(), buffer = gl.createBuffer(), stride = fields.reduce((n, [, size]) => n + size, 0) * 4; gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.quad); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0); gl.bindBuffer(gl.ARRAY_BUFFER, buffer); let at = 0;
    for (const [name, size] of fields) { const loc = gl.getAttribLocation(program.p, name); if (loc >= 0) { gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, at); gl.vertexAttribDivisor(loc, 1); } at += size * 4; }
    gl.bindVertexArray(null); return { vao, buffer, width: stride / 4 };
  }

  #build() {
    const gl = this.gl; this.quad = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, this.quad); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
    this.wall = this.#program(WALL_V, WALL_F); this.pane = this.#program(PANE_V, PANE_F); this.line = this.#program(LINE_V, LINE_F); this.copy = this.#program(WALL_V, COPY_F);
    this.plain = gl.createVertexArray(); gl.bindVertexArray(this.plain); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0); gl.bindVertexArray(null);
    this.panes = this.#instanced(this.pane, [['r', 4], ['s', 4], ['t', 2]]); this.lines = this.#instanced(this.line, [['r', 4], ['s', 4]]);
    this.tex = gl.createTexture(); this.fbo = gl.createFramebuffer(); this.frames = 0;
  }

  /** How long the last picture took to come; true when the canvas has another size and has to be painted again. */
  beat(ms) { if (ms >= 1500 || !this.asked || !this.pace.add(ms)) return false; this.resize(...this.asked); return true; }

  resize(w, h, dpr) {
    const was = this.asked; this.asked = [w, h, dpr]; if (was && (was[0] !== w || was[1] !== h || was[2] !== dpr)) this.pace = new Pace(); dpr *= this.pace.res;
    const key = `${w}x${h}@${dpr}`; if (key === this.size) return; this.size = key; this.dpr = dpr; const W = Math.max(1, Math.round(w * dpr)), H = Math.max(1, Math.round(h * dpr)); this.canvas.width = W; this.canvas.height = H;
    const gl = this.gl; gl.bindTexture(gl.TEXTURE_2D, this.tex); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, W, H, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    for (const k of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, k, gl.NEAREST); for (const k of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE);
    gl.bindFramebuffer(gl.FRAMEBUFFER, this.fbo); gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.tex, 0); gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  }

  #fill(set, rows, write) { const gl = this.gl, data = new Float32Array(rows.length * set.width); rows.forEach((row, i) => data.set(write(row), i * set.width)); gl.bindBuffer(gl.ARRAY_BUFFER, set.buffer); gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW); }

  /** One picture. Coordinates in CSS pixels; `dx, dy` is where the stage starts inside the canvas. */
  draw({ panes, lines, day = 0, look = 0, dx = 0, dy = 0 }) {
    if (this.lost) return; const gl = this.gl, k = this.dpr, W = this.canvas.width, H = this.canvas.height; this.frames++; gl.viewport(0, 0, W, H); gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.disable(gl.BLEND);
    const use = (prog, extra = {}) => { gl.useProgram(prog.p); for (const [name, v] of Object.entries({ res: [W, H], dpr: k, day, look, ...extra })) if (prog.u[name]) Array.isArray(v) ? gl.uniform2f(prog.u[name], v[0], v[1]) : gl.uniform1f(prog.u[name], v); };
    use(this.wall); gl.bindVertexArray(this.plain); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    if (panes.length) {
      this.#fill(this.panes, panes, (p) => [(p.x + dx) * k, (p.y + dy) * k, p.w * k, p.h * k, p.on, p.lum, p.red, 0, p.tilt, p.near || 0]); use(this.pane); gl.enable(gl.BLEND); gl.blendEquation(gl.FUNC_ADD); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.bindVertexArray(this.panes.vao); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, panes.length);
    }
    if (lines.length) {      // each stretch takes the brightest of what crosses it, so corners do not burn; then all of it is added
      this.#fill(this.lines, lines, (l) => [(l.ax + dx) * k, (l.ay + dy) * k, (l.bx + dx) * k, (l.by + dy) * k, l.ia, l.ib, l.wide || 1.5, l.red || 0]);
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.fbo); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); use(this.line); gl.enable(gl.BLEND); gl.blendEquation(gl.MAX); gl.bindVertexArray(this.lines.vao); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, lines.length);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.blendEquation(gl.FUNC_ADD); gl.blendFunc(gl.ONE, day > 0.5 ? gl.ONE_MINUS_SRC_ALPHA : gl.ONE); gl.useProgram(this.copy.p); gl.bindTexture(gl.TEXTURE_2D, this.tex); gl.bindVertexArray(this.plain); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    gl.bindVertexArray(null);
  }
}
