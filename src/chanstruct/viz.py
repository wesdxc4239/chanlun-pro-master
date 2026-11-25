"""HTML 可视化：把原始K线、包含处理、分型、笔、线段、中枢、信号分层叠加。

输出为单文件 HTML（无外部依赖），用于人工核对。所有结构都带层开关。
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict

_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>__TITLE__</title>
<style>
  :root { color-scheme: light; }
  body { margin:0; font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif; background:#0f1115; color:#d7dce5; }
  header { padding:10px 16px; border-bottom:1px solid #232936; display:flex; gap:16px; align-items:center; flex-wrap:wrap; }
  h1 { font-size:14px; margin:0; font-weight:600; letter-spacing:.5px; }
  .meta { font-size:12px; color:#8b93a7; }
  .layers { display:flex; gap:12px; flex-wrap:wrap; font-size:12px; }
  label { display:flex; gap:4px; align-items:center; cursor:pointer; user-select:none; }
  #wrap { position:relative; width:100%; }
  canvas { display:block; width:100%; background:#0f1115; }
  .tip { position:absolute; pointer-events:none; background:rgba(20,24,32,.95); border:1px solid #2c3444;
         border-radius:6px; padding:6px 8px; font-size:12px; display:none; white-space:pre; }
  footer { padding:8px 16px; font-size:12px; color:#8b93a7; }
  code { color:#9ad1ff; }
</style>
</head>
<body>
<header>
  <h1>缠论结构分层视图</h1>
  <span class="meta" id="meta"></span>
  <div class="layers" id="layers"></div>
</header>
<div id="wrap"><canvas id="cv"></canvas><div class="tip" id="tip"></div></div>
<footer>绿=上涨笔/线段　红=下跌笔/线段　灰框=包含合并K线　蓝框=中枢区间　虚线=中枢波动区间　▲▼=分型　●=买卖点信号</footer>
<script>
const DATA = __DATA__;
const cv = document.getElementById('cv');
const ctx = cv.getContext('2d');
const tip = document.getElementById('tip');

const LAYERS = [
  ['candles','原始K线',true],
  ['merged','包含合并',true],
  ['fractals','分型',true],
  ['bis','笔',true],
  ['segments','线段',true],
  ['pivots','中枢',true],
  ['signals','信号',true],
];
const show = {};
const layersEl = document.getElementById('layers');
LAYERS.forEach(([k,label,on]) => {
  show[k]=on;
  const l=document.createElement('label');
  const cb=document.createElement('input'); cb.type='checkbox'; cb.checked=on;
  cb.onchange=()=>{ show[k]=cb.checked; draw(); };
  l.appendChild(cb); l.appendChild(document.createTextNode(label));
  layersEl.appendChild(l);
});

const bars = DATA.bars || [];
document.getElementById('meta').textContent =
  `${DATA.symbol||''} ${DATA.level||''} · bars=${DATA.bar_count} · config=${DATA.config_hash}`;

let view = { padL:58, padR:16, padT:16, padB:34 };
let scale = { min:0, max:1, w:0, h:0, x0:0, x1:0 };

function resize(){
  const dpr = window.devicePixelRatio || 1;
  const w = document.getElementById('wrap').clientWidth || 1200;
  const h = Math.max(420, Math.min(760, Math.round(window.innerHeight*0.72)));
  cv.width = Math.round(w*dpr); cv.height = Math.round(h*dpr);
  cv.style.height = h+'px';
  ctx.setTransform(dpr,0,0,dpr,0,0);
  scale.w = w; scale.h = h;
}
function priceRange(){
  let mn=Infinity, mx=-Infinity;
  for(const b of bars){ if(b.low<mn) mn=b.low; if(b.high>mx) mx=b.high; }
  if(!isFinite(mn)){ mn=0; mx=1; }
  const p=(mx-mn)*0.06||1; return [mn-p, mx+p];
}
const xOf = i => view.padL + (i+0.5) * ((scale.w-view.padL-view.padR)/Math.max(1,bars.length));
const yOf = p => view.padT + (scale.max-p)/(scale.max-scale.min) * (scale.h-view.padT-view.padB);

function grid(){
  ctx.clearRect(0,0,scale.w,scale.h);
  ctx.strokeStyle='#1b2130'; ctx.lineWidth=1; ctx.font='11px sans-serif'; ctx.fillStyle='#6b7488';
  for(let k=0;k<=4;k++){
    const p = scale.min + (scale.max-scale.min)*k/4;
    const y = yOf(p);
    ctx.beginPath(); ctx.moveTo(view.padL,y); ctx.lineTo(scale.w-view.padR,y); ctx.stroke();
    ctx.fillText(p.toFixed(1), 6, y+4);
  }
  const step = Math.max(1, Math.floor(bars.length/10));
  for(let i=0;i<bars.length;i+=step){
    const x=xOf(i);
    ctx.beginPath(); ctx.moveTo(x,view.padT); ctx.lineTo(x,scale.h-view.padB); ctx.stroke();
    ctx.fillText((bars[i].dt||'').slice(5,10), x-14, scale.h-view.padB+16);
  }
}
function candles(){
  const bw = Math.max(1, (scale.w-view.padL-view.padR)/bars.length*0.62);
  for(const b of bars){
    const x=xOf(b.index);
    const up = b.close>=b.open;
    ctx.strokeStyle = up? '#2ecc71':'#e74c3c';
    ctx.fillStyle = up? '#2ecc7133':'#e74c3c33';
    ctx.lineWidth=1;
    ctx.beginPath(); ctx.moveTo(x,yOf(b.high)); ctx.lineTo(x,yOf(b.low)); ctx.stroke();
    const y1=yOf(Math.max(b.open,b.close)), y2=yOf(Math.min(b.open,b.close));
    ctx.fillRect(x-bw/2, y1, bw, Math.max(1,y2-y1));
    ctx.strokeRect(x-bw/2, y1, bw, Math.max(1,y2-y1));
  }
}
function merged(){
  ctx.strokeStyle='#8b93a7'; ctx.lineWidth=1;
  for(const m of DATA.merged||[]){
    const x1=xOf(m.src_start), x2=xOf(m.src_end);
    ctx.strokeRect(x1, yOf(m.high), Math.max(1,x2-x1), Math.max(1,yOf(m.low)-yOf(m.high)));
  }
}
function fractals(){
  for(const f of DATA.fractals||[]){
    const x=xOf(f.src_idx), y=yOf(f.price);
    ctx.fillStyle = f.kind==='top' ? '#ff7ab6' : '#5ad1ff';
    ctx.beginPath();
    if(f.kind==='top'){ ctx.moveTo(x,y-8); ctx.lineTo(x-5,y+2); ctx.lineTo(x+5,y+2); }
    else { ctx.moveTo(x,y+8); ctx.lineTo(x-5,y-2); ctx.lineTo(x+5,y-2); }
    ctx.closePath(); ctx.fill();
  }
}
function polyline(items, width, alpha){
  if(!items.length) return;
  ctx.lineWidth=width; ctx.globalAlpha=alpha;
  for(let k=0;k+1<items.length;k++){
    const a=items[k], b=items[k+1];
    const up = b.price >= a.price;
    ctx.strokeStyle = up ? '#2ecc71' : '#e74c3c';
    ctx.beginPath(); ctx.moveTo(xOf(a.src), yOf(a.price)); ctx.lineTo(xOf(b.src), yOf(b.price)); ctx.stroke();
  }
  ctx.globalAlpha=1;
}
function bis(){
  const pts=[];
  for(const b of DATA.bis||[]){ if(!pts.length) pts.push({src:b.start.extreme_src, price:b.start.price});
    pts.push({src:b.end.extreme_src, price:b.end.price}); }
  polyline(pts, 1.6, 0.95);
  ctx.fillStyle='#9ad1ff'; ctx.font='10px sans-serif';
  for(const b of DATA.bis||[]){
    const x=(xOf(b.start.extreme_src)+xOf(b.end.extreme_src))/2;
    const y=(yOf(b.start.price)+yOf(b.end.price))/2;
    ctx.fillText(`笔${b.idx}${b.tentative?'?':''}`, x-10, y-3);
  }
}
function segs(){
  const list = DATA.segments||[];
  ctx.font='10px sans-serif';
  for(const s of list){
    const x1=xOf(s.start.extreme_src), y1=yOf(s.start.price);
    const x2=xOf(s.end.extreme_src), y2=yOf(s.end.price);
    const up = s.direction==='up';
    ctx.strokeStyle = up ? '#2ecc71' : '#e74c3c';
    ctx.lineWidth = 3.4;
    ctx.globalAlpha = s.tentative ? 0.55 : 0.95;
    ctx.setLineDash(s.tentative ? [7,5] : []);
    ctx.beginPath(); ctx.moveTo(x1,y1); ctx.lineTo(x2,y2); ctx.stroke();
    ctx.setLineDash([]); ctx.globalAlpha = 1;
    ctx.fillStyle = up ? '#2ecc71' : '#e74c3c';
    for(const p of [[x1,y1],[x2,y2]]){
      ctx.fillRect(p[0]-3, p[1]-3, 6, 6);
    }
    const mx=(x1+x2)/2, my=(y1+y2)/2;
    ctx.fillStyle='#e6ebf5';
    const gap = s.gap ? (s.gap_closed ? ' 缺口已封闭' : ' 缺口未封闭') : '';
    ctx.fillText(`线段${s.idx} ${s.case} ${s.bi_count}笔${gap}${s.tentative?' 待定':''}`, mx-24, my-7);
  }
}
function pivots(){
  for(const p of DATA.pivots||[]){
    const segsAll = DATA.segments||[];
    const s0 = segsAll.find(s=>s.idx===p.seg_start), s1 = segsAll.find(s=>s.idx===p.seg_end);
    if(!s0||!s1) continue;
    const x1=xOf(s0.start.extreme_src), x2=xOf(s1.end.extreme_src);
    ctx.fillStyle = 'rgba(90,150,255,0.10)';
    ctx.strokeStyle = p.state==='newborn' ? '#7a86ff' : '#5a96ff';
    ctx.lineWidth=1; ctx.setLineDash([]);
    ctx.fillRect(x1, yOf(p.zg), x2-x1, yOf(p.zd)-yOf(p.zg));
    ctx.strokeRect(x1, yOf(p.zg), x2-x1, yOf(p.zd)-yOf(p.zg));
    ctx.setLineDash([4,4]); ctx.strokeStyle='#3f6fbf';
    ctx.beginPath(); ctx.moveTo(x1,yOf(p.gg)); ctx.lineTo(x2,yOf(p.gg));
    ctx.moveTo(x1,yOf(p.dd)); ctx.lineTo(x2,yOf(p.dd)); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle='#9fc2ff'; ctx.font='10px sans-serif';
    ctx.fillText(`中枢${p.idx} ${p.state}`, x1+3, yOf(p.zg)-3);
  }
}
function signals(){
  for(const s of DATA.signals||[]){
    const x=xOf(s.bar_index), y=yOf(s.price);
    const buy = s.direction==='up';
    ctx.beginPath(); ctx.arc(x,y,4.5,0,Math.PI*2);
    ctx.fillStyle = buy ? '#ffd166' : '#ff8a5c'; ctx.fill();
    ctx.fillStyle='#0f1115'; ctx.font='9px sans-serif';
    ctx.fillText(s.kind, x+6, y+(buy?10:-6));
  }
}

function draw(){
  resize(); [scale.min, scale.max] = priceRange();
  grid();
  if(show.candles) candles();
  if(show.merged) merged();
  if(show.pivots) pivots();
  if(show.segments) segs();
  if(show.bis) bis();
  if(show.fractals) fractals();
  if(show.signals) signals();
}
window.addEventListener('resize', draw);
draw();
</script>
</body>
</html>
"""


def render_html(snapshot: Any, title: str = "缠论结构视图") -> str:
    data = snapshot.to_dict() if hasattr(snapshot, "to_dict") else snapshot
    return _TEMPLATE.replace("__TITLE__", title).replace("__DATA__", json.dumps(data, ensure_ascii=False, default=str))


def write_html(snapshot: Any, path: str, title: str = "缠论结构视图") -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(render_html(snapshot, title))
    return path
