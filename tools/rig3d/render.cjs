// Run from the project root. Use the offline scene and a private headless browser.
const {spawn}=require('node:child_process'),{once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),{pathToFileURL}=require('node:url');
const {chromium}=require(path.resolve('build/ui-test/node_modules/playwright-core'));
require('./build.cjs');
const winFF='C:/tools/ffmpeg/bin/ffmpeg.exe';
const exe=process.env.FFMPEG||(fs.existsSync(winFF)?winFF:'ffmpeg');
const prefix=path.resolve('media/out/phase3-rig');
const width=1920, fps=30;
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true});
 let encoder,finished=false;
 try{
  const page=await browser.newPage({viewport:{width:1280,height:720}});
  let problem;
  page.on('pageerror',e=>problem=e);
  await page.goto(pathToFileURL(prefix+'.html')+'?film=1');
  if(problem)throw problem;
  const frames=await page.evaluate(([w,hz])=>{resizeRig(w,w*9/16);return Math.round(hz*timeCuts.at(-1))},[width,fps]);
  encoder=spawn(exe,['-hide_banner','-loglevel','error','-y','-f','image2pipe','-framerate',String(fps),'-vcodec','mjpeg','-i','pipe:0',
   '-an','-vf','scale=in_range=full:out_range=tv:in_color_matrix=bt601:out_color_matrix=bt709,format=yuv420p',
   '-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709',
   '-c:v','libx264','-preset','veryfast','-threads','5','-crf','16','-movflags','+faststart',
   '-metadata','title=Колесо · Фаза 3 — устройство установки',prefix+'.mp4'],{windowsHide:true,stdio:['pipe','ignore','inherit']});
  const complete=new Promise(resolve=>encoder.on('close',resolve));
  encoder.on('error',e=>problem=e);
  encoder.stdin.on('error',e=>problem=e);
  const start=Date.now();
  for(let i=0;i<frames;i++){
   if(problem)throw problem;
   const buf=Buffer.from(await page.evaluate(t=>showFrame(t,.965),(i+.5)/fps),'base64');
   if(buf.length<12000)throw Error('Empty frame '+i);
   if(i===60)fs.writeFileSync(prefix+'.jpg',buf);
   if(!encoder.stdin.write(buf))await once(encoder.stdin,'drain');
   if((i+1)%90===0||i===0)console.log(i+1,'/',frames,'elapsed s',Math.round((Date.now()-start)/1000));
  }
  encoder.stdin.end();
  const code=await complete;
  if(code||problem)throw problem||Error('FFmpeg exit '+code);
  finished=true;
 }finally{if(encoder&&!finished)encoder.kill();await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
