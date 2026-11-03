const CONFIG = window.APP_CONFIG;
const q=document.getElementById('q'),sort=document.getElementById('sort'),
      size=document.getElementById('size'),pager=document.getElementById('pager'),
      list=document.getElementById('list'),empty=document.getElementById('empty'),
      count=document.getElementById('count'),tabs=document.getElementById('tabs'),
      subtabs=document.getElementById('subtabs'),catManage=document.getElementById('catManage'),
      catList=document.getElementById('catList'),catAdd=document.getElementById('catAdd');

const BASE=CONFIG.BASE;
const SUBCAT_CATS=CONFIG.SUBCAT_CATS;
let page=1,activeCat=CONFIG.defaultCat,activeSubcat='';
function updateSubtabsVisibility(){
  subtabs.classList.toggle('hide',!SUBCAT_CATS.includes(activeCat));
}
updateSubtabsVisibility();
tabs.addEventListener('click',e=>{
  const btn=e.target.closest('.tab');
  if(!btn)return;
  tabs.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  activeCat=btn.dataset.cat;
  activeSubcat='';
  subtabs.querySelectorAll('.subtab').forEach(b=>b.classList.remove('active'));
  subtabs.querySelector('.subtab[data-subcat=""]')?.classList.add('active');
  updateSubtabsVisibility();
  page=1;apply();
});
subtabs.addEventListener('click',e=>{
  const gear=e.target.closest('#catGear');
  if(gear){catManage.classList.toggle('show');return;}
  const btn=e.target.closest('.subtab');
  if(!btn)return;
  subtabs.querySelectorAll('.subtab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  activeSubcat=btn.dataset.subcat;
  page=1;apply();
});
catAdd.addEventListener('click',async()=>{
  const name=prompt('新分类名称:');
  if(!name)return;
  const r=await fetch(BASE+'/api/categories',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name})});
  if(r.ok)location.reload();else alert('创建失败');
});
catList.addEventListener('click',async e=>{
  const id=e.target.dataset.id;
  if(!id)return;
  if(e.target.classList.contains('rename')){
    const name=prompt('新名称:');
    if(!name)return;
    const r=await fetch(BASE+'/api/categories/rename',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id,name})});
    if(r.ok)location.reload();else alert('改名失败');
  }else if(e.target.classList.contains('del')){
    if(!confirm('删除该分类？其下论文会变为未分类。'))return;
    const r=await fetch(BASE+'/api/categories/delete',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id})});
    if(r.ok)location.reload();else alert('删除失败');
  }
});
function renderPager(total,per){
  pager.innerHTML='';
  if(!per||total<=per)return;
  const pages=Math.ceil(total/per);
  const mk=(label,p,opts={})=>{
    const b=document.createElement('button');
    b.textContent=label;
    if(opts.active)b.classList.add('active');
    if(opts.disabled)b.disabled=true;
    else b.addEventListener('click',()=>{page=p;apply();window.scrollTo(0,0);});
    pager.appendChild(b);
  };
  const dot=()=>{const s=document.createElement('span');s.className='ellipsis';s.textContent='…';pager.appendChild(s);};
  mk('‹',page-1,{disabled:page<=1});
  const nums=new Set();
  if(pages<10){
    for(let i=1;i<=pages;i++)nums.add(i);
  }else{
    for(let i=1;i<=3;i++)nums.add(i);
    for(let i=pages-2;i<=pages;i++)nums.add(i);
    for(let i=page-1;i<=page+1;i++)nums.add(i);
  }
  let prev=0;
  for(let i=1;i<=pages;i++){
    if(!nums.has(i))continue;
    if(i-prev>1)dot();
    mk(String(i),i,{active:i===page});
    prev=i;
  }
  mk('›',page+1,{disabled:page>=pages});
}
// ---- series (合集) grouping: members fold under their head entry ----
const all=[...list.querySelectorAll('li')];
const membersOf=new Map(); // head href -> member <li>[]
for(const li of all){
  const p=li.dataset.parent;
  if(p){if(!membersOf.has(p))membersOf.set(p,[]);membersOf.get(p).push(li);}
}
const units=all.filter(li=>!li.dataset.parent);
const expanded=new Set();
const moreRows=new Map(); // head href -> "展开全部" row
const previewIn=document.getElementById('preview');
let previewN=parseInt(localStorage.getItem('seriesPreview')??'2',10);
if(!(previewN>=0))previewN=2;
previewIn.value=previewN;
for(const li of units){
  const h=li.dataset.head,ms=h&&membersOf.get(h);
  if(!ms)continue;
  li.classList.add('series');
  li._ts=Math.max(+li.dataset.mtime,...ms.map(m=>+m.dataset.mtime));
  for(const m of ms)m.classList.add('member');
  const row=document.createElement('li');
  row.className='more hide';row.dataset.head=h;
  moreRows.set(h,row);
}
function updateBadges(){
  for(const [h,ms] of membersOf){
    const head=units.find(u=>u.dataset.head===h);
    if(!head)continue;
    const hasRd=ms.some(m=>m.querySelector('.rd'));
    const done=ms.filter(m=>m.dataset.read==='1').length;
    head.querySelector('.badge').textContent='合集 '+ms.length+' 篇'+(hasRd?' · 已读 '+done+'/'+ms.length:'');
  }
}
updateBadges();
const tsOf=li=>li._ts??+li.dataset.mtime;
function apply(){
  const kw=q.value.trim().toLowerCase();
  const hit=li=>!kw||li.dataset.name.includes(kw);
  const sortBy=sort.value;
  const [k,d]=sortBy.split('-'),asc=d==='asc';
  const cmp=(a,b)=>{
    const va=k==='time'?tsOf(a):a.dataset.name;
    const vb=k==='time'?tsOf(b):b.dataset.name;
    return (va<vb?-1:va>vb?1:0)*(asc?1:-1);
  };
  const matchedMembers=new Map();
  const filtered=units.filter(li=>{
    if(activeCat&&li.dataset.cat!==activeCat)return false;
    if(activeSubcat&&(activeSubcat==='none'?li.dataset.subcat:li.dataset.subcat!==activeSubcat))return false;
    const ms=membersOf.get(li.dataset.head);
    if(ms&&kw){
      const mm=ms.filter(hit);
      if(mm.length){matchedMembers.set(li.dataset.head,mm);return true;}
    }
    return hit(li);
  });
  filtered.sort(cmp);
  for(const li of all)li.classList.add('hide');
  for(const r of moreRows.values())r.classList.add('hide');
  const per=+size.value;
  const total=filtered.length;
  const pages=per?Math.max(1,Math.ceil(total/per)):1;
  if(page>pages)page=pages;
  if(page<1)page=1;
  const start=per?(page-1)*per:0,end=per?start+per:total;
  for(const li of filtered.slice(start,end)){
    li.classList.remove('hide');list.appendChild(li);
    const h=li.dataset.head,ms=membersOf.get(h);
    if(!ms)continue;
    const fold=li.querySelector('.fold');
    let shown,more=null;
    if(matchedMembers.has(h)){
      shown=matchedMembers.get(h).slice().sort(cmp);
    }else{
      const sorted=ms.slice().sort(cmp);
      if(expanded.has(h)){
        shown=sorted;
        if(sorted.length>previewN)more='收起';
      }else{
        shown=sorted.slice(0,previewN);
        if(sorted.length>shown.length)more='展开全部 +'+(sorted.length-shown.length);
      }
    }
    for(const m of shown){m.classList.remove('hide');list.appendChild(m);}
    const row=moreRows.get(h);
    if(more){row.textContent=more;row.classList.remove('hide');list.appendChild(row);}
    fold.textContent=(shown.length&&!more)||expanded.has(h)||matchedMembers.has(h)?'▾':'▸';
  }
  count.textContent=total+(activeCat?'':' 篇');
  empty.style.display=total?'none':'block';
  renderPager(total,per);
}
function toggleSeries(h){
  // keep the series card where it is on screen; apply() rebuilds the list
  const head=units.find(u=>u.dataset.head===h);
  const before=head.getBoundingClientRect().top;
  if(expanded.has(h))expanded.delete(h);else expanded.add(h);
  apply();
  window.scrollBy(0,head.getBoundingClientRect().top-before);
}
list.addEventListener('click',e=>{
  const fold=e.target.closest('.fold');
  if(fold){toggleSeries(fold.closest('li').dataset.head);return;}
  const more=e.target.closest('li.more');
  if(more)toggleSeries(more.dataset.head);
});
previewIn.addEventListener('change',()=>{
  const n=parseInt(previewIn.value,10);
  previewN=n>=0?n:0;
  previewIn.value=previewN;
  localStorage.setItem('seriesPreview',String(previewN));
  expanded.clear();
  apply();
});
list.addEventListener('change',async e=>{
  const cb=e.target.closest('.rd');
  if(cb){
    const li=cb.closest('li'),read=cb.checked;
    li.classList.toggle('read',read);
    li.dataset.read=read?'1':'0';updateBadges();
    try{
      const r=await fetch(BASE+'/api/read',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({key:cb.dataset.key,read})});
      if(!r.ok)throw new Error(r.status);
    }catch(err){
      cb.checked=!read;li.classList.toggle('read',!read);li.dataset.read=!read?'1':'0';updateBadges();
      alert('保存失败: '+err);
    }
    return;
  }
  const sel=e.target.closest('.catsel');
  if(sel){
    const li=sel.closest('li'),prev=li.dataset.subcat,category_id=sel.value;
    li.dataset.subcat=category_id;
    try{
      const r=await fetch(BASE+'/api/category',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({key:sel.dataset.key,category_id:category_id||null})});
      if(!r.ok)throw new Error(r.status);
      apply();
    }catch(err){
      sel.value=prev;li.dataset.subcat=prev;
      alert('保存失败: '+err);
    }
  }
});
q.addEventListener('input',()=>{page=1;apply();});
sort.addEventListener('change',()=>{page=1;apply();});
size.addEventListener('change',()=>{page=1;apply();});
apply();
