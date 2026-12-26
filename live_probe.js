({rows, watch, switches, outputs, capture, camera, warmup, hold, layer_pairs, hide}) => {
  // Always compare the physics-on and dry meshes at the very same input.
  const {raw, pose, pids, meta, model} = probe;
  const {drawables:d, canvasinfo:u, parameters:p} = raw._model;
  const unit=u.PixelsPerUnit;
  const idx=name=>{
    const hits=meta.flatMap((v,i)=>v.id===name||v.name===name?[i]:[]);
    if(hits.length!==1)throw Error("Missing or ambiguous drawable: "+name);
    return hits[0];
  };
  if(outputs.length && !model.internalModel.physics)throw Error("No active physics");
  for(const id of outputs)if(!pids.includes(id))throw Error("Missing output: "+id);
  for(const id of Object.keys(rows[0])){
    const j=pids.indexOf(id);
    if(j<0 || outputs.includes(id))throw Error("Missing or passive channel: "+id);
    if(rows.some(r=>r[id]<p.minimumValues[j]-1e-5 || r[id]>p.maximumValues[j]+1e-5))
      throw Error("Outside model range: "+id+"; recalibrate both runs explicitly");
  }
  pose({},0,false);
  const streams=Object.entries(watch).map(([name,r])=>{
    const i=idx(name), v=d.vertexPositions[i].slice(), points=[];
    const box=r.box||[0,0,1,1];
    for(let k=0;k<v.length;k+=2){
      const x=(u.CanvasOriginX+v[k]*unit)/u.CanvasWidth;
      const y=(u.CanvasOriginY-v[k+1]*unit)/u.CanvasHeight;
      if(x>=box[0]&&x<=box[2]&&y>=box[1]&&y<=box[3])points.push(k);
    }
    if(!points.length)throw Error("No rest vertices inside region: "+name);
    return {name,i,v,points,alpha:d.opacities[i],old:null,prev:null};
  });
  const pairs=switches.map(v=>v.map(idx));
  const order=layer_pairs.map(v=>[idx(v.top),idx(v.base)]);
  const ablate=hide.map(n=>d.ids[idx(n)]);
  const area=(v,a,b,c)=>(v[b]-v[a])*(v[c+1]-v[a+1])-(v[c]-v[a])*(v[b+1]-v[a+1]);
  const rest=d.vertexPositions.map(v=>v.slice());
  const [cx,cy,span]=camera;
  probe.camera(720/(span*u.CanvasWidth),cx*u.CanvasWidth,cy*u.CanvasHeight);
  for(let j=0;j<warmup;j++)pose(rows[0],1,false);
  const frames=[], photos={};
  const wanted=new Set(capture);
  for(let f=0;f<rows.length+hold;f++){
    const input=rows[Math.min(rows.length-1,f)];
    pose(input,0,false);
    const dry=streams.map(s=>d.vertexPositions[s.i].slice());
    pose(input,1,false);
    if(!p.values.every(Number.isFinite))throw Error("Non-finite parameter at "+f);
    const flips=[], bad=[], frame={flips,bad,watch:{},switches:[]};
    for(let i=0;i<d.ids.length;i++){
      const t=d.indices[i], v=d.vertexPositions[i];
      if(!v.every(Number.isFinite)||!Number.isFinite(d.opacities[i]))bad.push(meta[i].name);
      if(d.opacities[i]<.01)continue;
      for(let k=0;k<t.length;k+=3){
        const x=t[k]*2,y=t[k+1]*2,z=t[k+2]*2;
        const a=area(rest[i],x,y,z);
        if(a!==0 && area(v,x,y,z)*a<=0){flips.push(meta[i].name);break}
      }
    }
    for(const [j,s] of streams.entries()){
      const v=d.vertexPositions[s.i], opacity=d.opacities[s.i];
      let drift=0, effect=0, accel=0, meanX=0,meanY=0,step=0;
      for(const k of s.points){
        drift=Math.max(drift,Math.hypot(v[k]-s.v[k],v[k+1]-s.v[k+1]));
        effect=Math.max(effect,Math.hypot(v[k]-dry[j][k],v[k+1]-dry[j][k+1]));
        if(s.prev)step=Math.max(step,Math.hypot(v[k]-s.prev[k],v[k+1]-s.prev[k+1]));
        if(s.old){
          meanX+=v[k]-2*s.prev[k]+s.old[k];
          meanY+=v[k+1]-2*s.prev[k+1]+s.old[k+1];
        }
      }
      if(s.old){
        for(const k of s.points)accel=Math.max(accel,Math.hypot(
          v[k]-2*s.prev[k]+s.old[k]-meanX/s.points.length,
          v[k+1]-2*s.prev[k+1]+s.old[k+1]-meanY/s.points.length));
      }
      const q=x=>+(x*unit).toFixed(5);
      frame.watch[s.name]={alpha:+Math.abs(opacity-s.alpha).toFixed(6),visible:opacity>.01,
        drift:q(drift),effect:q(effect),step:q(step),accel:q(accel)};
      s.old=s.prev;s.prev=v.slice();
    }
    for(const [down,up,soft] of pairs){
      const o=d.opacities;
      frame.switches.push([o[down]+o[up]+o[soft],Math.min(o[down],o[up])]);
    }
    frame.layers=order.map(([a,b])=>[d.opacities[a],d.opacities[b],d.renderOrders[a]-d.renderOrders[b]]);
    if(wanted.has(f))photos[f]=[probe.inspect(),...ablate.map(id=>probe.inspect(null,[id]))];
    frames.push(frame);
  }
  return {frames,photos,canvas:[u.CanvasWidth,u.CanvasHeight],sample_counts:
    Object.fromEntries(streams.map(s=>[s.name,s.points.length]))};
}
