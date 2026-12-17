import { useEffect, useRef } from "react";
import { moving } from "./motion";

/** La perle : l'IA. Sphère calculée dans la carte graphique, avec les interférences colorées d'une vraie nacre.
 *  `energy` : activité du moteur, de 0 à 1. `mood` : gain ou perte du jour, de -1 à 1, qui teinte légèrement ses reflets. */
const VERT = "attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}";
const FRAG = `precision highp float;
uniform float t,e,m,k;uniform vec2 r,q;
float h(vec3 p){p=fract(p*.3183+.1);p*=17.;return fract(p.x*p.y*p.z*(p.x+p.y+p.z));}
float n(vec3 x){vec3 i=floor(x),f=fract(x);f=f*f*(3.-2.*f);
return mix(mix(mix(h(i),h(i+vec3(1,0,0)),f.x),mix(h(i+vec3(0,1,0)),h(i+vec3(1,1,0)),f.x),f.y),mix(mix(h(i+vec3(0,0,1)),h(i+vec3(1,0,1)),f.x),mix(h(i+vec3(0,1,1)),h(i+vec3(1,1,1)),f.x),f.y),f.z);}
float b(vec3 p){return n(p)*.55+n(p*2.1+3.)*.28+n(p*4.3+7.)*.17;}
void main(){
 vec2 u=(gl_FragCoord.xy*2.-r)/min(r.x,r.y)*1.32;
 float a=atan(u.y,u.x),s=t*(.16+e*.5);
 float w=(n(vec3(cos(a)*1.6,sin(a)*1.6,s*2.))-.5)*(.035+e*.11);
 float d0=length(u-q);w+=k*.07*sin(d0*16.-t*13.)*exp(-d0*2.2);
 float l=length(u)/(1.+w);
 float px=2.6/min(r.x,r.y);
 float al=1.-smoothstep(1.-px*1.6,1.+px*.4,l);
 vec3 c=vec3(0.);
 if(l<1.02){
  float z=sqrt(max(0.,1.-l*l));vec3 N=normalize(vec3(u,z+.0001));
  vec3 P=vec3(N.x*cos(s*.5)+N.z*sin(s*.5),N.y,N.z*cos(s*.5)-N.x*sin(s*.5));
  vec3 W=P*1.5+vec3(b(P*1.4+s),b(P*1.4-s+4.),b(P*1.4+9.))*1.7;
  float f=b(W);
  vec3 g=vec3(b(W+vec3(.06,0,0))-f,b(W+vec3(0,.06,0))-f,0.)*(2.2+e*2.2);
  vec3 M=normalize(N+g);float v=clamp(M.z,0.,1.),F=pow(1.-v,2.2);
  vec3 R=reflect(vec3(0,0,-1),M);
  float ph=.95*(1.-v)+f*1.25+.08*sin(s);
  vec3 film=.5+.5*cos(6.2832*(ph+vec3(.02,.30,.62)));
  film=mix(vec3(dot(film,vec3(.33))),film,.46);film=.30+film*.78;film*=vec3(1.04,.99,1.);
  film=mix(film,film*vec3(.72,1.18,.98),max(0.,m)*.7);film=mix(film,film*vec3(1.22,.8,.78),max(0.,-m)*.7);
  float key=smoothstep(.50,.80,R.y+.16*R.x)*smoothstep(1.02,.86,R.y);
  float side=smoothstep(.62,.95,-R.x+.1*R.y)*.5;
  float spec=pow(max(0.,dot(R,normalize(vec3(-.45,.68,.58)))),46.);
  float dif=clamp(dot(M,normalize(vec3(-.4,.62,.68))),0.,1.);
  c=vec3(.020,.018,.020)+film*(.07+dif*dif*.34+F*.72)+film*key*.42+mix(film,vec3(1.),.4)*side*.32+vec3(1.,.97,.93)*spec*.95;
  c*=.62+.38*smoothstep(-1.1,.5,u.y);
  c+=film*pow(F,3.)*e*.5;
 }
 float gl=exp(-max(0.,l-1.)*7.)*(1.-al)*(.10+e*.20)*smoothstep(1.31,1.04,l);
 vec3 ha=mix(vec3(.95,.84,.86),m>0.?vec3(.6,.95,.8):vec3(1.,.6,.54),min(1.,abs(m))*.8);
 c=pow(c,vec3(.88));
 gl_FragColor=vec4(c*al+ha*gl,al+gl);
}`;

export function Perle({ size, energy = 0.15, mood = 0, className }: { size: number; energy?: number; mood?: number; className?: string }) {
  const cv = useRef<HTMLCanvasElement>(null), want = useRef({ energy, mood });
  want.current = { energy, mood };
  useEffect(() => {
    const c = cv.current!, gl = c.getContext("webgl", { alpha: true, premultipliedAlpha: true, antialias: false, powerPreference: "low-power" });
    if (!gl) { c.style.display = "none"; return; }
    const dpr = Math.min(2, devicePixelRatio || 1) * (size > 220 ? 0.8 : 1);
    c.width = c.height = Math.round(size * dpr);
    const sh = (k: number, src: string) => { const s = gl.createShader(k)!; gl.shaderSource(s, src); gl.compileShader(s); return s; };
    const p = gl.createProgram()!;
    gl.attachShader(p, sh(gl.VERTEX_SHADER, VERT)); gl.attachShader(p, sh(gl.FRAGMENT_SHADER, FRAG)); gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) { c.style.display = "none"; return; }
    gl.useProgram(p);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.bindAttribLocation(p, 0, "p"); gl.vertexAttribPointer(gl.getAttribLocation(p, "p"), 2, gl.FLOAT, false, 0, 0);
    const U = Object.fromEntries(["t", "e", "m", "k", "r", "q"].map((n) => [n, gl.getUniformLocation(p, n)]));
    let raf = 0, seen = true, e = want.current.energy, m = want.current.mood, k = 0, q = [0, 0], time = 20, last = 0;
    const draw = () => {
      gl.viewport(0, 0, c.width, c.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform1f(U.t, time); gl.uniform1f(U.e, e); gl.uniform1f(U.m, m); gl.uniform1f(U.k, k); gl.uniform2f(U.r, c.width, c.height); gl.uniform2f(U.q, q[0], q[1]);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    if (!moving()) { draw(); return () => gl.getExtension("WEBGL_lose_context")?.loseContext(); }
    const frame = (t: number) => {
      const dt = Math.min(0.05, (t - last) / 1000); last = t; time += dt;
      e += (want.current.energy - e) * dt * 2.2; m += (want.current.mood - m) * dt * 2; k *= 1 - dt * 1.6;
      draw(); raf = requestAnimationFrame(frame);
    };
    const run = () => { cancelAnimationFrame(raf); if (seen && !document.hidden) raf = requestAnimationFrame(frame); };
    const io = new IntersectionObserver(([x]) => { seen = x.isIntersecting; run(); });
    io.observe(c); document.addEventListener("visibilitychange", run);
    const host = c.parentElement!;
    const tap = (ev: PointerEvent) => { const o = c.getBoundingClientRect(); q = [((ev.clientX - o.left) / o.width * 2 - 1) * 1.32, (1 - (ev.clientY - o.top) / o.height * 2) * 1.32]; k = 1; };
    host.addEventListener("pointerdown", tap);
    return () => { cancelAnimationFrame(raf); io.disconnect(); document.removeEventListener("visibilitychange", run); host.removeEventListener("pointerdown", tap); gl.getExtension("WEBGL_lose_context")?.loseContext(); };
  }, [size]);
  return (
    <span aria-hidden className={"relative block shrink-0 " + (className ?? "")} style={{ width: size, height: size }}>
      <span className="absolute inset-[12%] rounded-full" style={{ background: "radial-gradient(circle at 35% 28%, #4a4341, #151212 55%, #080707)" }} />
      <canvas ref={cv} className="absolute inset-0 size-full" />
    </span>
  );
}
