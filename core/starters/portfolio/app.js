// Replace the example contact and work with your public details before publishing.
const profile = {
  bio: 'I bring design and code together to build expressive websites, interactive tools and motion studies.',
  email: 'hello@example.com',
  skills: ['JavaScript', 'HTML & CSS', 'Canvas', 'UI Design', 'Motion'],
  projects: [
    ['Flux', 'Generative sculpture', 'A rotating study of light and depth. The hero draws a twisted ring one thread at a time, with a motion control for a quieter experience.'],
    ['Offset', 'Geometric composition', 'A set of nested squares explores the point where a precise grid starts to look organic. Each layer rotates a fraction more than the last.'],
    ['Signal', 'Wave illustration', 'Overlapping sine waves form a landscape of changing frequencies. Small shifts in phase create the illusion of folds in fabric.']
  ]
};
const get = id => document.getElementById(id);
const tau = Math.PI * 2;
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
let playing = !reduced.matches;
let visible = true;
let frame, phase = 0, last = 0;

function flux(canvas, t) {
  const ctx = canvas.getContext('2d');
  const size = Math.min(canvas.width, canvas.height);
  ctx.setTransform(size,0,0,size,canvas.width/2,canvas.height/2);
  ctx.clearRect(-1,-1,2,2);
  ctx.rotate(-0.55);
  ctx.globalCompositeOperation = 'lighter';
  ctx.lineWidth = 0.0012;
  // Each thread follows a torus with an elliptical cross-section and two twists.
  for (let j=0;j<116;j++) {
    const v = tau*j/116;
    const a = .157*Math.cos(v), b = .074*Math.sin(v);
    ctx.beginPath();
    for (let k=0;k<=192;k++) {
      const u = tau*k/192;
      const angle = 2*u+t;
      const r = .305 + a*Math.cos(angle) - b*Math.sin(angle);
      const z = a*Math.sin(angle) + b*Math.cos(angle) + .093*Math.sin(3*u+t);
      const x = r*Math.cos(u), y = .75*r*Math.sin(u) + .66*z;
      if (k===0) ctx.moveTo(x,y); else ctx.lineTo(x,y);
    }
    ctx.strokeStyle = 'rgba(255,91,26,'+(.3+.17*Math.cos(2*v+t))+')';
    ctx.stroke();
  }
}
function animate(now) {
  if (now-last>32) {
    phase += Math.min(64,now-last)*.00036;
    flux(get('hero'),phase);
    last=now;
  }
  frame=requestAnimationFrame(animate);
}
function syncMotion() {
  cancelAnimationFrame(frame);
  get('motion').textContent = playing ? 'Ⅱ' : '▶';
  get('motion').setAttribute('aria-label', playing ? 'Pause animation' : 'Play animation');
  if (playing && visible && !document.hidden) frame=requestAnimationFrame(animate);
}
get('motion').onclick=()=>{playing=!playing;syncMotion();};
document.addEventListener('visibilitychange',syncMotion);
reduced.addEventListener('change',()=>{playing=!reduced.matches;syncMotion();});
new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;syncMotion();}).observe(get('hero'));

function artwork(canvas, n) {
  if (n===0) return flux(canvas,1.3);
  const ctx=canvas.getContext('2d');
  ctx.resetTransform();
  ctx.clearRect(0,0,640,400);
  ctx.translate(320,200);
  if (n===1) {
    ctx.strokeStyle='#c8beff';
    ctx.lineWidth=2;
    for (let i=0;i<46;i++) {
      const r=150-i*2.7;
      ctx.rotate(.015+i*.002);
      ctx.strokeRect(-r,-r,2*r,2*r);
    }
  } else {
    ctx.strokeStyle='#b9e7b3';
    ctx.lineWidth=1.5;
    for (let j=0;j<56;j++) {
      ctx.beginPath();
      for (let x=-320;x<=320;x+=3) {
        const y=(j-28)*3+Math.sin(x*.016+j*.058)*64+Math.sin(x*.031-j*.04)*29;
        ctx.lineTo(x,y);
      }
      ctx.stroke();
    }
  }
}
function renderPortfolio(data) {
  get('bio').textContent=data.bio;
  get('mail').textContent=data.email;
  get('mail').href='mailto:'+data.email;
  for(const skill of data.skills) {
    const item=document.createElement('li');
    item.textContent=skill;
    get('skill-list').append(item);
  }
  data.projects.forEach(([name,category,description],n)=>{
    const item=document.createElement('button');
    item.className='project';
    const canvas=document.createElement('canvas');
    canvas.width=640; canvas.height=400;
    canvas.setAttribute('aria-hidden','true');
    artwork(canvas,n);
    const title=document.createElement('h3');
    title.textContent=name;
    const arrow=document.createElement('span');
    arrow.textContent='↗';
    title.append(arrow);
    const label=document.createElement('p');
    label.textContent=category;
    item.append(canvas,title,label);
    item.onclick=()=>{
      get('project-title').textContent=name;
      get('description').textContent=description;
      artwork(get('detail'),n);
      document.querySelector('dialog').showModal();
    };
    get('work').append(item);
  });
  get('copy').onclick=async()=>{
    try {
      await navigator.clipboard.writeText(data.email);
      get('copy').textContent='Copied ✓';
    } catch { get('copy').textContent='Select email above'; }
    setTimeout(()=>{get('copy').textContent='Copy email';},2200);
  };
  get('close').onclick=()=>document.querySelector('dialog').close();
}
renderPortfolio(profile);
flux(get('hero'),0);
syncMotion();
