import { useEffect, useRef } from "react";

/* The liquid field behind the glass: slow, domain-warped colour pools drawn in WebGL.
   Falls back to a CSS gradient when WebGL is unavailable. Honors reduced motion. */

const FRAG = `
precision mediump float;
uniform vec2 u_res; uniform float u_time; uniform vec2 u_mouse;
uniform vec3 u_base, u_a, u_b, u_c; uniform float u_gain;
float hash(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float noise(vec2 p){ vec2 i = floor(p), f = fract(p); vec2 u = f*f*(3.0-2.0*f);
  return mix(mix(hash(i), hash(i+vec2(1,0)), u.x), mix(hash(i+vec2(0,1)), hash(i+vec2(1,1)), u.x), u.y); }
float fbm(vec2 p){ float v = 0.0, a = 0.5; for(int i=0;i<4;i++){ v += a*noise(p); p = p*2.03 + vec2(13.1, 7.7); a *= 0.5; } return v; }
void main(){
  vec2 uv = gl_FragCoord.xy / u_res.xy; vec2 p = uv; p.x *= u_res.x / u_res.y;
  float t = u_time * 0.045;
  vec2 m = (u_mouse - 0.5) * 0.18;
  vec2 q = vec2(fbm(p*1.25 + vec2(t, -t*0.7) + m), fbm(p*1.25 + vec2(5.2 - t*0.6, 1.3 + t)));
  vec2 r = vec2(fbm(p*1.6 + 3.2*q + vec2(1.7, 9.2) + t*0.9), fbm(p*1.6 + 3.2*q + vec2(8.3, 2.8) - t*0.7));
  float f = fbm(p*1.1 + 2.6*r);
  vec3 col = u_base;
  col = mix(col, u_a, smoothstep(0.25, 0.95, f) * 0.85 * u_gain);
  col = mix(col, u_b, smoothstep(0.35, 1.05, length(q)) * 0.65 * u_gain);
  col = mix(col, u_c, smoothstep(0.45, 1.0, r.y) * 0.55 * u_gain);
  float caustic = pow(smoothstep(0.52, 0.9, fbm(p*3.0 + 4.0*r + t*2.0)), 3.0);
  col += caustic * 0.07 * u_gain;
  float vig = smoothstep(1.25, 0.25, length(uv - 0.5));
  col *= mix(0.72, 1.0, vig);
  gl_FragColor = vec4(col, 1.0);
}`;
const VERT = `attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }`;

const PALETTE = {
  dark: { base: [0.02, 0.03, 0.065], a: [0.07, 0.24, 0.62], b: [0.3, 0.2, 0.68], c: [0.03, 0.42, 0.4], gain: 0.78 },
  light: { base: [0.9, 0.93, 0.98], a: [0.62, 0.78, 1.0], b: [0.8, 0.74, 1.0], c: [0.66, 0.93, 0.89], gain: 1.0 },
};

export function Fluid({ theme }: { theme: "dark" | "light" }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const themeRef = useRef(theme);
  themeRef.current = theme;

  useEffect(() => {
    const canvas = ref.current!;
    const gl = canvas.getContext("webgl", { antialias: false, alpha: false, powerPreference: "low-power" });
    if (!gl) return;
    const make = (type: number, src: string) => { const s = gl.createShader(type)!; gl.shaderSource(s, src); gl.compileShader(s); return s; };
    const prog = gl.createProgram()!;
    gl.attachShader(prog, make(gl.VERTEX_SHADER, VERT));
    gl.attachShader(prog, make(gl.FRAGMENT_SHADER, FRAG));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { canvas.style.display = "none"; return; }
    gl.useProgram(prog);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, "p");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const U = (n: string) => gl.getUniformLocation(prog, n);
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let mouse = [0.5, 0.5], target = [0.5, 0.5], raf = 0, last = 0, alive = true;
    const size = () => {
      const scale = 0.5;           // the field is soft: half resolution is enough and keeps it cheap
      canvas.width = Math.max(2, Math.floor(canvas.clientWidth * scale));
      canvas.height = Math.max(2, Math.floor(canvas.clientHeight * scale));
      gl.viewport(0, 0, canvas.width, canvas.height);
    };
    const move = (e: PointerEvent) => { target = [e.clientX / window.innerWidth, 1 - e.clientY / window.innerHeight]; };
    const draw = (now: number) => {
      if (!alive) return;
      raf = requestAnimationFrame(draw);
      if (document.hidden || now - last < 33) return;      // about thirty frames a second
      last = now;
      mouse = [mouse[0] + (target[0] - mouse[0]) * 0.04, mouse[1] + (target[1] - mouse[1]) * 0.04];
      const pal = PALETTE[themeRef.current];
      gl.uniform2f(U("u_res"), canvas.width, canvas.height);
      gl.uniform1f(U("u_time"), still ? 12 : now / 1000);
      gl.uniform2f(U("u_mouse"), mouse[0], mouse[1]);
      gl.uniform3fv(U("u_base"), pal.base); gl.uniform3fv(U("u_a"), pal.a); gl.uniform3fv(U("u_b"), pal.b); gl.uniform3fv(U("u_c"), pal.c);
      gl.uniform1f(U("u_gain"), pal.gain);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      if (still) cancelAnimationFrame(raf);
    };
    size();
    window.addEventListener("resize", size);
    window.addEventListener("pointermove", move, { passive: true });
    raf = requestAnimationFrame(draw);
    return () => { alive = false; cancelAnimationFrame(raf); window.removeEventListener("resize", size); window.removeEventListener("pointermove", move); };
  }, []);

  useEffect(() => {   // repaint once on a theme change when motion is reduced
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) window.dispatchEvent(new Event("resize"));
  }, [theme]);

  return <div className="fluid" aria-hidden="true"><canvas ref={ref} /></div>;
}
