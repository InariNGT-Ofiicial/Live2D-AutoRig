({rows, hair, seams, outputs, video}) => {
  // All coordinates are in artwork pixels, independent of renderer scale.
  const {app, model, raw, pose, meta, pids} = probe;
  const {drawables:d, canvasinfo:u, parameters:params} = raw._model;
  const unit = u.PixelsPerUnit;
  const find = name => {
    const hits = meta.flatMap((m,i) => m.id === name || m.name === name ? [i] : []);
    if (hits.length !== 1) throw Error('Missing or ambiguous drawable: ' + name);
    return hits[0];
  };
  if (hair && Object.values(hair).some(ids=>!Array.isArray(ids) || !ids.length))
    throw Error('Each hair group needs at least one drawable');
  const hairIds = hair ? Object.fromEntries(Object.entries(hair).map(([label, ids]) => [label, ids.map(find)]))
    : Object.fromEntries(meta.flatMap((m,i) => /^(side_hair_[lr]|twintail_[lr]|back_strand_[lr]|back hair|bang_[lcr])$/.test(m.name) ? [[m.name, [i]]] : []));
  const bands = seams.map(([left,right,y]) => {
    if (!(y > 0 && y < 1)) throw Error('Seam height must be a fraction in (0,1)');
    return [find(left),find(right),(u.CanvasOriginY - y * u.CanvasHeight)/unit];
  });
  function section(i,y) {
    if (d.opacities[i] < .01) return null;
    const v=d.vertexPositions[i], t=d.indices[i];
    let lo=Infinity,hi=-Infinity;
    for (let j=0;j<t.length;j++) {
      const a=t[j]*2, b=t[j%3===2?j-2:j+1]*2;
      if ((v[a+1]<y)===(v[b+1]<y)) continue;
      const x=v[a]+(y-v[a+1])/(v[b+1]-v[a+1])*(v[b]-v[a]);
      lo=Math.min(lo,x); hi=Math.max(hi,x);
    }
    return lo<=hi ? [lo,hi] : null;
  }
  const area=(v,i,j,k)=>(v[j*2]-v[i*2])*(v[k*2+1]-v[i*2+1])-(v[k*2]-v[i*2])*(v[j*2+1]-v[i*2+1]);
  pose({},0,false);
  const neutral=d.vertexPositions.map(v=>v.slice());
  const tips=Object.entries(hairIds).map(([name,ids])=>[name,ids.map(i=>{
    const v=neutral[i];
    const ix=Array.from({length:v.length/2},(_,j)=>j*2).sort((a,b)=>v[a+1]-v[b+1]);
    return [i,ix.slice(0,Math.ceil(ix.length*.06))];
  })]);
  function measure() {
    return tips.map(([,group])=>group.reduce((a,[i,ix])=>
      a+ix.reduce((s,j)=>s+d.vertexPositions[i][j],0)/ix.length,0)*unit/group.length);
  }
  const rest=rows.map(f=>{pose(f,0,false);return measure()});
  if (outputs.length && !model.internalModel.physics) throw Error('Physics did not load');
  const phys=outputs.map(id=>pids.indexOf(id));
  if (phys.includes(-1)) throw Error('A physics output is missing from the model');
  pose(rows[0],120,false);
  const frames=[];
  function advance(k) {
    pose(rows[k],1,false);
    const bad=[],flips=[];
    for (let i=0;i<d.ids.length;i++) {
      const v=d.vertexPositions[i];
      if (!Number.isFinite(d.opacities[i]) || !v.every(Number.isFinite)) bad.push(d.ids[i]);
      if (d.opacities[i]<.01) continue;
      const tr=d.indices[i];
      for (let j=0;j<tr.length;j+=3) {
        const a=tr[j],b=tr[j+1],c=tr[j+2];
        if (area(neutral[i],a,b,c)*area(v,a,b,c)<0) {
          flips.push(d.ids[i]);break;
        }
      }
    }
    if (!params.values.every(Number.isFinite)) bad.push("parameters");
    const limits=phys.filter(i=>params.values[i]>=params.maximumValues[i] || params.values[i]<=params.minimumValues[i]).map(i=>pids[i]);
    const gaps=bands.map(([a,b,y])=>{
      const l=section(a,y),r=section(b,y);
      return l && r ? +((r[0]-l[1])*unit).toFixed(3) : null;
    });
    const dx=measure().map((v,i)=>+(v-rest[k][i]).toFixed(3));
    const result={bad,flips,limits,gaps,dx};
    frames.push(result);
    return result;
  }
  const canvas=document.createElement('canvas');
  canvas.width=1080; canvas.height=720;
  const g=canvas.getContext('2d');
  const labels=['Blink & gaze','Turn & brake','Hair inertia','Lip sync'];
  function capture(k){
    const r=advance(k);
    app.renderer.render(app.stage);
    g.fillStyle='#efeade';g.fillRect(0,0,720,720);g.drawImage(app.view,0,0,720,720);
    g.fillStyle='#18292d';g.fillRect(720,0,360,720);
    const text=(v,x,y,size,color='#fff3d8')=>{
      g.font='600 '+size+'px system-ui,sans-serif';g.fillStyle=color;g.fillText(v,x,y,304);
    };
    const stage=k<180?0:k<420?1:k<1080?2:3;
    text('AUTORIG    /    0'+(stage+1),748,55,19,'#92d9be');
    text(labels[stage],748,109,34);
    text('F '+k+'   •   '+(k/60).toFixed(2)+' / 28 s',748,153,18);
    const keys=['AngleX','AngleY','AngleZ','EyeLOpen','EyeROpen','MouthOpenY'];
    keys.forEach((n,i)=>{
      const v=rows[k]['Param'+n];
      text(n,748,226+43*i,19,'#cad9d2');
      text(v===undefined?'—':v.toFixed(2),969,226+43*i,18);
    });
    text('Hair tip offset   /   px',748,523,18,'#ffda90');
    const scale=Math.max(1,u.CanvasWidth*.07);
    g.fillStyle='#647c79';g.fillRect(748,599,302,1);
    for(let i=0;i<tips.length;i++){
      g.strokeStyle=['#92d9be','#ffda90','#da9b9b'][i%3];g.lineWidth=1.6;g.beginPath();
      for(let j=Math.max(0,k-120);j<=k;j++){
        const y=599-58*Math.max(-1,Math.min(1,frames[j].dx[i]/scale));
        g.lineTo(1050-2.5*(k-j),y);
      }
      g.stroke();
    }
    if(!tips.length)text('No hair mapping',750,578,16);
    g.fillStyle='#92d9be';g.fillRect(720,714,360*(k+1)/rows.length,6);
    return canvas.toDataURL('image/jpeg',.95).split(',')[1];
  }
  if (!video) rows.forEach((_,k)=>advance(k));
  window.stress={capture,frames,hair:tips.map(([name])=>name)};
}
