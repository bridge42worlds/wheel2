#pragma once
// The four windows form one indivisible local turn. No prime testing here.
static unsigned enqueueGates(const bw::Plan& plan,Page& page,const bw::Profile& p,Status& st){
#ifdef MPU_DUAL
  (void)page;
  bool valid=readMpuGates(plan,p);
#else
  readGates(plan,page,p);
  bool valid=true;
#endif
  st.armed++;
  const uint8_t* ptr[4];
  uint16_t lengths[4];
  for(int i=0;i<4;i++){
    auto hw=p.hw[i];
    if(hw>=4)return 33;
#ifdef MPU_DUAL
    auto& g=mpuBuffers->windows[hw];
    if(g.peak>st.fifoPeak)st.fifoPeak=g.peak;
    st.drains+=g.reads;
    st.gateFault[hw]=g.fault;
    if(g.fault||!g.frames||g.frames>bd::kFrames){valid=false;continue;}
    ptr[i]=g.data;
    lengths[i]=g.frames;
#else
    auto& g=gate[hw];
    if(!g.valid){valid=false;continue;}
    ptr[i]=bytes[hw]+g.prefix;
    lengths[i]=(g.end-g.prefix)/6;
#endif
    st.ok[hw]++;
    st.counts[hw]+=lengths[i];
  }
  if(!valid)return 33;
  if(!rawQueue->push(st.armed,ptr,lengths))return 34;
  st.good++;
  return 0;
}
