import * as T from "./three.module.min.js";
const $ = q => document.querySelector(q);
const canvas = $("#world");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const clamp = (n, min=0, max=1) => Math.min(max, Math.max(min,n));
let audio;
$("#sound").onclick = async () => {
  if (!audio) {
    audio = new AudioContext();
    const volume = audio.createGain();
    volume.gain.value = 0.023;
    volume.connect(audio.destination);
    for (const freq of [110, 164.81, 220.3]) {
      const tone = audio.createOscillator();
      tone.frequency.value = freq;
      tone.connect(volume);
      tone.start();
    }
    await audio.resume();
  } else if (audio.state === "running") await audio.suspend();
  else await audio.resume();
  $("#sound").textContent =
    "Sound " + (audio.state === "running" ? "on" : "off");
};

const pages = [$(".intro"), ...document.querySelectorAll("article")];
const links = [...document.querySelectorAll(".steps a")];
const next = $(".next");
const pin = $(".pin");
let w,h,ratio,progress=0,angle=0,tilt=0,px=0,py=0,drag,active=-1;
let frame=0,last=0,time=0,visible=true,turn=0,lean=0;
function resize(){
  w=pin.clientWidth;
  h=pin.clientHeight;
  ratio=Math.min(devicePixelRatio,1.6,2048/w);
  stage?.resize();
  progress=clamp(scrollY/h,0,3);
  request();
}
function request(){
  if(!frame && visible) frame=requestAnimationFrame(render);
}
function chapter(index){
  active=index;
  links.forEach((a,i)=>{
    if(i===index) a.setAttribute("aria-current","step");
    else a.removeAttribute("aria-current");
    pages[i].inert=i!==index;
  });
  next.href=links[index+1]?.hash || "#workspace";
  next.textContent=index===3 ? $(".repo").textContent.trim()+" ↓" : "Next ↓";
  next.inert=!index;
}
function render(now){
  frame=0;
  const dt=Math.min(.06,(now-last)/1000);
  last=now;
  const still=reduced.matches || !stage;
  if(!still)time+=dt;
  const target=clamp(scrollY/h,0,3);
  const ease=still?1:1-Math.exp(-dt*10);
  progress+=(target-progress)*ease;
  if(Math.abs(progress-target)<.001) progress=target;
  turn+=(angle+px*.8-turn)*ease;
  lean+=(tilt+py*.21-lean)*ease;
  const p=still?Math.round(progress):progress;
  if(active!==Math.round(p)) chapter(Math.round(p));
  if(previous!==p){
    previous=p;
    pages.forEach((el,i)=>{
      const d=i-p;
      const alpha=clamp(1.24-Math.abs(d)*2.48);
      el.style.opacity=alpha;
      el.style.transform="translateY("+d*12+"vh)";
    });
    next.style.opacity=clamp(p*2-1);
  }
  stage?.draw(p,time,turn,lean);
  if(!still && stage)request();
}
let previous=-1;
canvas.onpointerdown=e=>{
  canvas.setPointerCapture(e.pointerId);
  drag=[e.clientX,e.clientY,angle,tilt];
};
canvas.onpointermove=e=>{
  if(drag){
    angle=drag[2]+(e.clientX-drag[0])*.009;
    tilt=clamp(drag[3]+(e.clientY-drag[1])*.004,-.32,.32);
  }else if(!reduced.matches){
    px=e.clientX/w-.5;
    py=e.clientY/h-.5;
  }
  request();
};
canvas.onlostpointercapture=()=>drag=null;
canvas.onpointerleave=()=>{px=py=0;request()};
$("#reset").onclick=()=>{angle=tilt=px=py=0;request()};
function go(i){
  scrollTo({top:clamp(i,0,4)*h,behavior:reduced.matches?"instant":"smooth"});
}
addEventListener("keydown",e=>{
  if(e.ctrlKey||e.metaKey||e.altKey||e.target!==canvas)return;
  const dir={ArrowRight:1,ArrowLeft:-1,ArrowDown:1,ArrowUp:-1}[e.key];
  if(!dir)return;
  e.preventDefault();
  if(e.key==="ArrowRight"||e.key==="ArrowLeft")angle+=dir*.24;
  else tilt=clamp(tilt+dir*.1,-.32,.32);
  request();
});
addEventListener("scroll",request,{passive:true});
addEventListener("resize",resize);
reduced.onchange=()=>{px=py=0;request()};
new IntersectionObserver(([entry])=>{
  visible=entry.isIntersecting;
  if(visible)request();
}).observe(pin);
function backdrop(w, h) {
  const image = document.createElement("canvas");
  image.width = w;
  image.height = h;
  const c = image.getContext("2d");
  c.translate(w / 2, h / 2);
  const g = c.createRadialGradient(0, 0, 0, 0, 0, Math.max(w * 0.64, h * 0.58));
  g.addColorStop(0, "#435db1");
  g.addColorStop(0.46, "#101744");
  g.addColorStop(1, "#03040a");
  c.fillStyle = g;
  c.fillRect(-w / 2, -h / 2, w, h);
  const radius = Math.max(w * 0.57, h * 0.68),
    step = radius / 8;
  const warp = (t) => radius * Math.tan(t / 8),
    z = (t) => 1 / Math.cos(t / 8);
  for (let i = -8; i < 8; i++) {
    for (let j = -8; j < 8; j++) {
      c.beginPath();
      c.moveTo(warp(i), j * step * z(i));
      c.lineTo(warp(i + 1), j * step * z(i + 1));
      c.lineTo(warp(i + 1), (j + 1) * step * z(i + 1));
      c.lineTo(warp(i), (j + 1) * step * z(i));
      c.closePath();
      c.fillStyle =
        "rgba(0,0,7," + (0.17 + 0.15 * Math.sin(i * 53 + j * 19)) + ")";
      c.fill();
    }
  }
  for (let k = -32; k <= 32; k++) {
    let t = k / 4;
    c.strokeStyle = k % 4 ? "#b7caff12" : "#010414b0";
    c.lineWidth = k % 4 ? 0.7 : 1.6;
    c.beginPath();
    c.moveTo(warp(t), -h);
    c.lineTo(warp(t), h);
    for (let i = -32; i <= 32; i++)
      c[i === -32 ? "moveTo" : "lineTo"](warp(i / 4), t * step * z(i / 4));
    c.stroke();
    if (k % 4 === 0)
      for (let j = -8; j <= 8; j++) {
        const u = warp(t),
          v = j * step * z(t),
          a = step * 0.05;
        c.fillStyle = "#a8c1ff50";
        c.fillRect(u - a, v - 1, 2 * a, 2);
        c.fillRect(u - 1, v - a, 2, 2 * a);
      }
  }
  c.setTransform(1,0,0,1,0,0);
  const copy=image.cloneNode();
  copy.getContext("2d").drawImage(image,0,0);
  const wall = new T.CanvasTexture(copy);
  c.clearRect(0,0,w,h);
  c.translate(w/2,h/2);
  const title=$("h1");
  c.fillStyle = "#fff";
  c.font = "800 240px Manrope";
  c.letterSpacing = "-11px";
  const m = c.measureText(title.textContent);
  c.scale(
    (w * 0.91) / (m.actualBoundingBoxRight + m.actualBoundingBoxLeft),
    Math.min(h * 0.226, w * .178) /
      (m.actualBoundingBoxAscent + m.actualBoundingBoxDescent),
  );
  c.fillText(
    title.textContent,
    (m.actualBoundingBoxLeft - m.actualBoundingBoxRight) / 2,
    (m.actualBoundingBoxAscent - m.actualBoundingBoxDescent) / 2,
  );
  const tex = new T.CanvasTexture(image);
  return {wall, letters:tex};
}
const background = `
uniform sampler2D wall,letters;
uniform float reveal;
uniform vec2 size;
vec3 surface(vec2 uv){
  vec3 env=texture2D(wall,uv).rgb;
  float shade=mix(.26,1.,smoothstep(.23,.72,uv.x));
  float word=texture2D(letters,uv).a;
  return mix(env*mix(1.,shade,reveal),vec3(.975,.985,1.),word*(1.-reveal));
}
`;
const shader = `
${background}
uniform float glass, beat;
uniform vec3 signalColor;
uniform vec3 tint;
varying vec3 N,V; varying float phase;
void main(){
 vec3 n=normalize(N),v=normalize(V);
 vec3 r=reflect(-v,n);
 float edge=pow(1.-abs(dot(n,v)),2.);
 vec2 p=gl_FragCoord.xy/size;
 vec2 offset=refract(-v,n,.64).xy*vec2(size.y/size.x,1.)*.27;
 vec2 split=offset*(.035+.11*edge);
 vec3 bg=vec3(surface(p+offset+split).r,surface(p+offset).g,surface(p+offset-split).b);
 float band=abs(r.y+.33*r.x+.15*sin(r.z*7.));
 float light=exp(-band*band*48.)+.78*exp(-abs(r.x+.58)*22.)+.48*exp(-abs(r.y-.7)*38.);
 float hair=pow(abs(sin(r.x*8.+r.y*3.)),65.);
 vec3 color=tint*(.18+.5*abs(r.x))+.09*vec3(.5,.6,1.)*sin(12.*r.z);
 color+=mix(tint,vec3(.92,.98,1.),.77)*light+hair*vec3(.18,.29,.46);
 color+=edge*vec3(.67,.85,1.1);
 color=mix(color*.92,color*.84+bg*vec3(.69,.74,1.1),glass);
 float distanceToPulse=abs(fract(phase-beat+.5)-.5);
 float strength=exp(-distanceToPulse*distanceToPulse*1800.);
 color=mix(color,signalColor*(.52+light)+edge*.55+bg*.5,strength*.8);
 gl_FragColor=vec4(color,1.);
}`;

const slider=$(".glass input");
slider.oninput=()=>{
  $("output").value=(slider.value/100).toFixed(2);
  request();
};
function createWorld(){
  const renderer=new T.WebGLRenderer({canvas,antialias:true});
  const scene=new T.Scene(),camera=new T.PerspectiveCamera(36,1,.1,40);
  const uniforms={
    wall:{value:null}, letters:{value:null}, size:{value:new T.Vector2()},
    beat:{value:0},
    signalColor:{value:new T.Color(Number(document.body.dataset.signal||0x9aa4b4)).convertLinearToSRGB()},
    tint:{value:new T.Vector3(.17,.29,1)},glass:{value:.82},reveal:{value:0},
  };
  const plane=new T.Mesh(new T.PlaneGeometry(2,2),new T.ShaderMaterial({
    uniforms,depthTest:false,depthWrite:false,
    vertexShader:"void main(){gl_Position=vec4(position.xy,0.,1.);}",
    fragmentShader:background+"void main(){gl_FragColor=vec4(surface(gl_FragCoord.xy/size),1.);}",
  }));
  plane.frustumCulled=false;
  plane.renderOrder=-1;
  scene.add(plane);
  const material=new T.ShaderMaterial({
    uniforms,
    vertexShader:`varying vec3 N,V; varying float phase;void main(){phase=uv.x;vec4 pos=modelViewMatrix*vec4(position,1.);N=normalMatrix*normal;V=-pos.xyz;gl_Position=projectionMatrix*pos;}`,
    fragmentShader:shader
  });
  const object=new T.Group();
  // A convex, double-edged shield. Pull the rim at the crest and tip toward the viewer.
  const outline=[[0,1.30],[.23,1.22],[.77,1.04],[1.12,.93],[1.17,.64],
    [1.12,-.10],[.93,-.57],[.52,-1.01],[0,-1.36],[-.52,-1.01],
    [-.93,-.57],[-1.12,-.10],[-1.17,.64],[-1.12,.93],[-.77,1.04],[-.23,1.22]];
  const border=new T.CatmullRomCurve3(outline.map(([x,y])=>new T.Vector3(x,y,.26-.28*x*x)),true);
  const rim=new T.Mesh(new T.TubeGeometry(border,240,.172,36,true),material);
  const back=new T.Mesh(new T.TubeGeometry(border,200,.081,24,true),material);
  back.position.z=-.26;
  object.add(rim,back);
  const faceGeometry=new T.ShapeGeometry(new T.Shape(
    border.getPoints(144).map(v=>new T.Vector2(v.x,v.y))));
  const face=new T.Mesh(faceGeometry,new T.ShaderMaterial({
    uniforms,side:T.DoubleSide,
    vertexShader:`varying vec2 point;
      void main(){point=position.xy;
      gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
    fragmentShader:background+`
      uniform float glass;
      uniform float beat;
      varying vec2 point;
      void main(){
        vec2 uv=gl_FragCoord.xy/size;
        vec2 warp=point*vec2(size.y/size.x,1.)*.065;
        vec3 ink=surface(uv-warp);
        float strip=abs(point.x+.36*point.y+.55*sin(beat*4.));
        vec3 reflection=vec3(.26,.4,1.)*(.28+.27*exp(-strip*strip*5.)+.17*abs(point.x));
        gl_FragColor=vec4(reflection+ink*glass*.34,1.);
      }`
  }));
  face.position.z=-.135;
  object.add(face);
  // The same beat travels along the rim and the service health trace.
  const wave=[[-1.13,.05],[-.72,.05],[-.56,.05],[-.39,.25],[-.18,-.22],
    [.05,.61],[.34,-.39],[.55,.05],[.73,.05],[1.13,.05]];
  const centerline=new T.CatmullRomCurve3(wave.map(([x,y])=>new T.Vector3(x,y,.36-.18*x*x)),
    false,"catmullrom",.14);
  const trace=new T.Mesh(new T.TubeGeometry(centerline,200,.063,20),new T.ShaderMaterial({
    uniforms,vertexShader:material.vertexShader,
    fragmentShader:`uniform vec3 signalColor; uniform float beat;
      varying vec3 N,V; varying float phase;
      void main(){
        float light=abs(dot(normalize(N),normalize(V)));
        float pulse=exp(-pow(abs(phase-fract(beat*2.))*13.,2.));
        vec3 tint=mix(signalColor,vec3(1.),.34+.48*pow(light,5.));
        gl_FragColor=vec4(tint*(.5+.5*light)+pulse*.48,1.);
      }`
  }));
  object.add(trace);
  scene.add(object);
  document.addEventListener("readiness",e=>{
    uniforms.signalColor.value.set(e.detail).convertLinearToSRGB();
    request();
  });
  function resize(){
    renderer.setSize(Math.round(w*ratio),Math.round(h*ratio),false);
    uniforms.size.value.set(canvas.width,canvas.height);
    camera.aspect=w/h;
    camera.updateProjectionMatrix();
    const textures=backdrop(canvas.width,canvas.height);
    for(const key of ["wall","letters"]){
      uniforms[key].value?.dispose();
      uniforms[key].value=textures[key];
    }
  }
  function draw(p,t,a,b){
    const u=clamp(p);
    const reveal=u*u*(3-2*u);
    uniforms.reveal.value=reveal;
    uniforms.glass.value=slider.value/100;
    const distance=6.48*Math.max(1,1.26/camera.aspect);
    camera.position.z=distance;
    object.position.x=.145*distance*camera.aspect*reveal;
    object.position.y=.03+.046*Math.sin(t*1.4);
    const sweep=Math.sin(p*Math.PI);
    object.rotation.set(.08+b+Math.sin(t*.6)*.1+sweep*.32,
      -.34+a+.19*Math.sin(t*.47)+.64*Math.sin(p*1.55)+sweep*.74,
      -.045+.05*Math.sin(t*.8)+sweep*.12);
    back.position.z=-.26-.32*Math.abs(sweep);
    trace.position.z=.23*Math.abs(sweep);
    object.scale.setScalar(1-.22*reveal+.065*Math.sin(Math.PI*p));
    uniforms.beat.value=t*.17+p/3;
    renderer.render(scene,camera);
  }
  return {resize,draw};
}
let stage;
if(canvas.getContext("webgl2",{antialias:true})){
  stage=createWorld();
  pin.classList.add("webgl");
  document.fonts.ready.then(resize);
}else{
  canvas.hidden=true;
  $(".glass").hidden=true;
  $("#reset").hidden=true;
}
resize();
