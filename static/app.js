const CONFIG = window.APP_CONFIG;
const q=document.getElementById('q'),sort=document.getElementById('sort'),
      size=document.getElementById('size'),pager=document.getElementById('pager'),
      list=document.getElementById('list'),empty=document.getElementById('empty'),
      count=document.getElementById('count'),tabs=document.getElementById('tabs'),
      subtabs=document.getElementById('subtabs'),catManage=document.getElementById('catManage'),
      catList=document.getElementById('catList'),catAdd=document.getElementById('catAdd'),
      items=[...list.querySelectorAll('li')];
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
function apply(){
  const kw=q.value.trim().toLowerCase();
  const filtered=items.filter(li=>
    (!activeCat||li.dataset.cat===activeCat)&&
    (!activeSubcat||(activeSubcat==='none'?!li.dataset.subcat:li.dataset.subcat===activeSubcat))&&
    (!kw||li.dataset.name.includes(kw))
  );
  const [k,d]=sort.value.split('-'),asc=d==='asc';
  filtered.sort((a,b)=>{
    const va=k==='time'?+a.dataset.mtime:a.dataset.name;
    const vb=k==='time'?+b.dataset.mtime:b.dataset.name;
    return (va<vb?-1:va>vb?1:0)*(asc?1:-1);
  });
  for(const li of items)li.classList.add('hide');
  const per=+size.value;
  const total=filtered.length;
  const pages=per?Math.max(1,Math.ceil(total/per)):1;
  if(page>pages)page=pages;
  if(page<1)page=1;
  const start=per?(page-1)*per:0,end=per?start+per:total;
  const visible=filtered.slice(start,end);
  for(const li of visible){li.classList.remove('hide');list.appendChild(li);}
  count.textContent=total+(activeCat?'':' 篇');
  empty.style.display=total?'none':'block';
  renderPager(total,per);
}
list.addEventListener('change',async e=>{
  const cb=e.target.closest('.rd');
  if(cb){
    const li=cb.closest('li'),read=cb.checked;
    li.classList.toggle('read',read);
    li.dataset.read=read?'1':'0';
    try{
      const r=await fetch(BASE+'/api/read',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({key:cb.dataset.key,read})});
      if(!r.ok)throw new Error(r.status);
    }catch(err){
      cb.checked=!read;li.classList.toggle('read',!read);li.dataset.read=!read?'1':'0';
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
