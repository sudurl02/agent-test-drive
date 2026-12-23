"""local/index.html(로컬 서버용 화면)을 GitHub Pages용 정적 화면 docs/index.html로 바꾼다.

정적 버전은 서버 없이 브라우저가 Google Identity Services로 직접 로그인하고
Drive·Slides API를 부른다. 토큰은 페이지 메모리에만 두고 저장하지 않는다.

실행: python tools/build_static.py
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "local" / "index.html"
OUT = ROOT / "docs" / "index.html"

# 공개되어도 되는 값이다. 클라이언트 ID는 비밀이 아니며, 클라이언트 보안 비밀번호는 쓰지 않는다.
CLIENT_ID = "385194438963-1bifdn1fdkcnn5ndqfuto9k8afs7jr6a.apps.googleusercontent.com"
ROOT_ID = "1a6zK89UDWFmBzKSqBkRIwiPoDGl0oM7h"
ROOT_NAME = "에이전트 테스트"

t = SRC.read_text(encoding="utf-8")


def rep(old, new):
    global t
    assert t.count(old) == 1, f"찾지 못했거나 둘 이상: {old[:60]!r}"
    t = t.replace(old, new)


# 1) 머리: 로그인 라이브러리, 검색엔진 제외
rep("</head>", '<meta name="robots" content="noindex">\n<script src="https://accounts.google.com/gsi/client" async defer></script>\n</head>')

# 2) 로그인 버튼
rep('<a class="btn" id="openDrive"', '<button class="btn primary" id="signin" style="display:none">Google로 로그인</button>\n    <a class="btn" id="openDrive"')

# 3) api(): 서버 호출을 Drive·Slides 직접 호출로 대체
old_api = t[t.index("async function api(url,body){"):t.index("function toast(msg,undo){")]
new_api = r'''/* ---------- Google API 직접 호출 (정적 버전) ---------- */
const CLIENT_ID="__CLIENT_ID__",SCOPE="https://www.googleapis.com/auth/drive";
const DRIVE="https://www.googleapis.com/drive/v3/files",SLIDES="https://slides.googleapis.com/v1/presentations";
const FIELDS="id,name,mimeType,modifiedTime,size,webViewLink,trashed";
let token=null,tokenExp=0,tokenClient=null;
const allowed=new Set([ROOT]);
const authed=()=>!!token&&Date.now()<tokenExp-30000;
const qs=o=>Object.entries(o).map(([k,v])=>encodeURIComponent(k)+"="+encodeURIComponent(v)).join("&");
async function gf(url,opt={}){
  if(!authed()){showLogin();throw new Error("로그인이 필요합니다.")}
  const r=await fetch(url,{...opt,headers:{...(opt.headers||{}),Authorization:"Bearer "+token}});
  if(!r.ok){let m="요청에 실패했습니다 ("+r.status+")";try{m=(await r.json()).error.message}catch{}throw new Error(m)}
  return r}
const gj=async(url,opt)=>(await gf(url,opt)).json();
const jsend=(url,method,body)=>gj(url,{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
/* 화면 단의 안전장치: 루트 폴더 밖 항목은 건드리지 않는다. (토큰 자체는 Drive 전체 권한이므로 보안 경계는 아님) */
async function inScope(id){
  if(allowed.has(id))return;
  let cur=id;
  for(let i=0;i<8;i++){
    const d=await gj(`${DRIVE}/${cur}?`+qs({fields:"id,parents"}));
    const p=(d.parents||[])[0];if(!p)break;
    if(allowed.has(p)){allowed.add(id);return}
    cur=p}
  throw new Error("이 폴더 밖의 항목은 다룰 수 없습니다.")}
async function api(url,body){
  const u=new URL(url,location.href),q=Object.fromEntries(u.searchParams),p=u.pathname.replace(/^.*\/api\//,"");
  if(p==="list"){
    const fid=q.folder||ROOT;await inScope(fid);
    const d=await gj(DRIVE+"?"+qs({q:`'${fid}' in parents and trashed=false`,pageSize:200,orderBy:"folder,name",fields:`files(${FIELDS})`}));
    d.files.forEach(f=>allowed.add(f.id));return{folder:{id:fid},files:d.files}}
  if(p==="deck"){
    await inScope(q.id);
    const d=await gj(`${SLIDES}/${q.id}?`+qs({fields:"title,slides(objectId,pageElements(shape(placeholder(type),text(textElements(textRun(content))))))"}));
    const slides=(d.slides||[]).map(s=>{
      let title=null;const lines=[];
      for(const e of s.pageElements||[]){
        const sh=e.shape||{};
        const txt=((sh.text||{}).textElements||[]).map(t=>(t.textRun||{}).content||"").join("").trim();
        if(!txt)continue;
        if(["TITLE","CENTERED_TITLE"].includes((sh.placeholder||{}).type)&&title===null)title=txt.replace(/[\n\v]/g," ");
        else lines.push(txt.slice(0,400))}
      if(title===null&&lines.length)title=lines.shift();
      return{id:s.objectId,title:title||"(제목 없음)",text:lines.slice(0,12)}});
    return{title:d.title||"",slides}}
  if(p==="folder"){await inScope(body.parent);return jsend(DRIVE+"?"+qs({fields:FIELDS}),"POST",{name:body.name,mimeType:FOLDER,parents:[body.parent]})}
  if(p==="rename"){await inScope(body.id);return jsend(`${DRIVE}/${body.id}?`+qs({fields:FIELDS}),"PATCH",{name:body.name})}
  if(p==="trash"){
    if(body.id===ROOT)throw new Error("루트 폴더는 지울 수 없습니다.");
    await inScope(body.id);return jsend(`${DRIVE}/${body.id}?`+qs({fields:FIELDS}),"PATCH",{trashed:!body.restore})}
  throw new Error("지원하지 않는 요청입니다.")}
async function download(f){
  try{const b=await(await gf(`${DRIVE}/${f.id}?alt=media`)).blob();
    const a=document.createElement("a");a.href=URL.createObjectURL(b);a.download=f.name;a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),10000)}catch(e){toast(e.message)}}
'''.replace("__CLIENT_ID__", CLIENT_ID)
t = t.replace(old_api, new_api)

# 4) load(): 로그인 전에는 안내만, 오류 문구 정리
rep("async function load(){\n  const cur=path[path.length-1];", "async function load(){\n  if(!authed()){showLogin();return}\n  const cur=path[path.length-1];")
rep('banner(e.message+" (로그인이 만료됐다면 터미널에서 gws auth login을 다시 실행하세요.)");render()', "banner(e.message);render()")

# 5) 받기: 링크 → 버튼(인증 헤더가 필요하므로 fetch)
rep('a.append(el("a",{class:"btn sm ghost",href:"/api/download?id="+f.id,"aria-label":f.name+" 다운로드"},"받기"));',
    'a.append(el("button",{class:"btn sm ghost","aria-label":f.name+" 다운로드",onclick:()=>download(f)},"받기"));')

# 6) 업로드: Drive 멀티파트 업로드
rep('''    x.open("POST","/api/upload?folder="+encodeURIComponent(path[path.length-1].id)+"&name="+encodeURIComponent(file.name)+"&type="+encodeURIComponent(file.type||"application/octet-stream"));
    x.setRequestHeader("X-Requested-With","agent-test-web");''',
    '''    if(!authed()){item.classList.add("fail");info.textContent=file.name+" — 로그인이 필요합니다.";showLogin();return res()}
    x.open("POST","https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name");
    x.setRequestHeader("Authorization","Bearer "+token);
    const bd="----bd"+Math.random().toString(36).slice(2);
    x.setRequestHeader("Content-Type","multipart/related; boundary="+bd);''')
rep("x.send(file)})}", '''x.send(new Blob([`--${bd}\\r\\nContent-Type: application/json; charset=UTF-8\\r\\n\\r\\n`+JSON.stringify({name:file.name,parents:[path[path.length-1].id]})+`\\r\\n--${bd}\\r\\nContent-Type: ${file.type||"application/octet-stream"}\\r\\n\\r\\n`,file,`\\r\\n--${bd}--`]))})}''')
rep('try{msg=JSON.parse(x.responseText).error}catch{}', 'try{const j=JSON.parse(x.responseText).error;msg=j.message||j}catch{}')
rep('— 서버에 연결하지 못했습니다.', '— 업로드에 실패했습니다.')

# 7) 썸네일: 인증이 필요한 API라 비동기로 주소를 받아 img에 넣는다
rep("const thumb=(id,page,size)=>`/api/thumb?id=${id}&page=${encodeURIComponent(page)}&size=${size}`;", '''const thumbCache={};
async function setThumb(img,id,page,size){
  const k=id+"|"+page+"|"+size;img.dataset.k=k;
  try{
    if(!thumbCache[k])thumbCache[k]=gj(`${SLIDES}/${id}/pages/${encodeURIComponent(page)}/thumbnail?`+qs({"thumbnailProperties.thumbnailSize":size,"thumbnailProperties.mimeType":"PNG"})).then(d=>d.contentUrl);
    const url=await thumbCache[k];if(img.dataset.k===k)img.src=url;
  }catch(e){delete thumbCache[k];img.classList.remove("loading")}}
function thumbImg(id,page,size){const i=el("img",{alt:"",loading:"lazy"});setThumb(i,id,page,size);return i}''')
rep('img.src=thumb(f.id,d.slides[0].id,"MEDIUM")', 'setThumb(img,f.id,d.slides[0].id,"MEDIUM")')
rep('el("img",{alt:"",loading:"lazy",src:thumb(f.id,s.id,"SMALL")})', 'thumbImg(f.id,s.id,"SMALL")')
rep('img.src=thumb(V.file.id,sl.id,"LARGE");', 'setThumb(img,V.file.id,sl.id,"LARGE");')

# 8) 로그인 처리 + 시작
rep("load();\n</script>", r'''/* ---------- 로그인 (Google Identity Services, 토큰은 메모리에만) ---------- */
function initAuth(){
  if(!window.google||!google.accounts){return setTimeout(initAuth,200)}
  tokenClient=google.accounts.oauth2.initTokenClient({client_id:CLIENT_ID,scope:SCOPE,callback:()=>{}})}
$("#signin").onclick=()=>{
  if(!tokenClient)return toast("로그인 준비 중입니다. 잠시 뒤 다시 눌러 주세요.");
  tokenClient.callback=r=>{
    if(r.error){toast("로그인에 실패했습니다: "+r.error);return}
    token=r.access_token;tokenExp=Date.now()+(+r.expires_in)*1000;$("#signin").style.display="none";load()};
  tokenClient.error_callback=e=>toast(e.type==="popup_closed"?"로그인 창이 닫혔습니다.":"로그인 창을 열지 못했습니다. 팝업 차단을 확인하세요.");
  tokenClient.requestAccessToken({})};
function showLogin(){
  crumbs();setStatus(false);$("#status").textContent="로그인 필요";
  const b=$("#signin");b.style.display="";b.textContent=token?"다시 로그인":"Google로 로그인";
  $("#decks").style.display="none";$("#count").textContent="";
  $("#card").replaceChildren(el("div",{class:"empty"},el("strong",{},"Google 로그인이 필요합니다"),
    `본인 계정으로 로그인하면 Drive의 '${ROOT_NAME}' 폴더를 불러옵니다. 로그인 정보는 이 탭의 메모리에만 있고, Google 외의 서버로 보내지 않습니다.`,
    el("div",{style:"margin-top:16px"},el("button",{class:"btn primary",onclick:()=>$("#signin").click()},"Google로 로그인"))))}
initAuth();load();
</script>''')

# 9) 자리표시자 채우기
t = t.replace("__ROOT_ID__", ROOT_ID).replace("__ROOT_NAME__", ROOT_NAME)
assert "__" not in t.replace("__proto__", ""), "남은 자리표시자가 있습니다"
OUT.parent.mkdir(exist_ok=True)
OUT.write_text(t, encoding="utf-8")
print("saved", OUT, len(t), "bytes")
