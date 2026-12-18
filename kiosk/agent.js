let request
let session
function forget(){
 if(session)fetch('/api/forget',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sessionId:session}),keepalive:true}).catch(()=>{})
 session=null
}
window.addEventListener('pagehide',forget)
function action(text,fn,cls='wide',parent=panel){
 const b=document.createElement('button')
 b.textContent=text
 b.className=cls
 b.onclick=fn
 parent.append(b)
 return b
}
async function enterAgent(){
 show('로컬 연결','이음이와<br>대화하기','이 노트북에서 자료를 검색합니다. 답변 생성에는 팀의 외부 AI 서비스가 사용됩니다.',mascot('연결을 확인하고 있어요.'),1)
 const job=request=new AbortController()
 try{
  const res=await fetch('/api/status',{signal:job.signal,cache:'no-store'})
  if(!res.ok)throw Error()
  const status=await res.json()
  if(job.signal.aborted)return
  if(status.connected)return ask()
  access()
 }catch{
  if(!job.signal.aborted)panel.textContent='로컬 앱에 연결하지 못했어요. 실행 창을 확인하세요.'
 }
}
function access(){
 show('팀 이용 코드','내 노트북에서<br>연결하기','팀에서 받은 이용 코드만 입력하세요. 브라우저와 파일에 코드를 저장하지 않습니다.',mascot('팀 이용 코드를 입력하세요')+
 '<div class="box">주소가 127.0.0.1인지 확인하세요. Gemini API 키는 입력하지 마세요.</div>'+
 '<form autocomplete="off" class="row"><input type="password" aria-label="팀 이용 코드" autocomplete="off" maxlength="160" required placeholder="팀 이용 코드" style="flex:1;min-width:0;padding:14px;font-size:22px"><button class="primary">적용하기</button></form><p class="sub" id="authStatus">첫 질문을 보낼 때 팀 서버가 코드를 확인합니다.</p>',1)
 const job=request=new AbortController()
 $('form').onsubmit=async e=>{
  e.preventDefault()
  const field=$('input'),button=$('form button')
  button.disabled=true
  try{
   const body=JSON.stringify({code:field.value.trim(),remember:false})
   field.value=''
   const r=await fetch('/api/access',{method:'POST',headers:{'Content-Type':'application/json'},body,signal:job.signal})
   if(!r.ok||!(await r.json()).connected)throw Error()
   if(!job.signal.aborted)ask()
  }catch{
   if(!job.signal.aborted){
    $('#authStatus').textContent='연결하지 못했어요. 코드와 실행 창을 확인해 주세요.'
    button.disabled=false
   }
  }
 }
}
const stages={
 queued:'앞선 요청을 마무리하고 있어요',prepare:'질문을 확인하고 있어요',
 intent:'질문의 목적을 파악하고 있어요',dialogue:'대화 내용을 정리하고 있어요',
 search:'민원 자료를 검색하고 있어요',index:'검색 자료를 준비하고 있어요',
 match:'관련 자료를 찾고 있어요',rerank:'자료의 관련성을 비교하고 있어요',
 review:'누락된 자료를 확인하고 있어요',resume:'추가 조건을 확인하고 있어요',
 graph:'연결된 자료를 확인하고 있어요',law:'근거 법령을 확인하고 있어요',
 office:'담당 기관을 확인하고 있어요',answer:'답변을 작성하고 있어요'
}
const problems={
 access:'팀 이용 권한을 확인하지 못했어요.',quota:'팀 이용 한도에 도달했어요.',
 unavailable:'팀의 답변 서비스가 준비되지 않았어요. 팀 운영자에게 확인해 주세요.',
 busy:'팀의 답변 서비스에 요청이 몰렸어요. 잠시 뒤 다시 시도하세요.',
 connection:'중계 서버 또는 외부 모델 연결이 지연되거나 실패했어요.',
 blocked:'표시할 수 없는 응답이에요. 개인정보를 제외하고 다시 질문하세요.',
 format:'답변 형식이 올바르지 않아요.',reply:'모델이 답변을 완성하지 못했어요.',
 search:'로컬 검색 자료를 불러오지 못했어요.',internal:'로컬 Agent 내부에서 처리 오류가 발생했어요.',
 cancelled:'요청이 취소되었습니다.',network:'브라우저와 노트북 앱 사이의 연결이 끊어졌어요.',
 timeout:'120초 동안 진행 정보가 도착하지 않았어요.',invalid:'요청 형식이나 길이를 확인해 주세요.',
 stream:'완료 응답을 받기 전에 연결이 끝났어요.',client:'화면에서 답변을 표시하지 못했어요.'
}
async function readAnswer(response,notify){
 const check=row=>{
  if(row.type==='error'||!response.ok){
   throw new Error(Object.hasOwn(problems,row.code)?row.code:response.status===422?'invalid':'network')
  }
  if(row.type==='progress'&&Object.hasOwn(stages,row.stage))notify(row.stage)
  if(row.type==='result'||(!row.type&&row.answer)){
   if(typeof row.answer!=='string'||!row.answer.trim())throw new Error('format')
   return row
  }
 }
 if(!response.headers.get('content-type')?.includes('application/x-ndjson')){
  const result=check(await response.json())
  if(!result)throw new Error('format')
  return result
 }
 const reader=response.body.getReader(), decoder=new TextDecoder()
 let pending=''
 try{
  while(true){
   const {done,value}=await reader.read()
   notify()
   pending+=decoder.decode(value,{stream:!done})
   const lines=pending.split('\n')
   pending=done?'':lines.pop()
   for(const line of lines){
    if(!line.trim())continue
    const result=check(JSON.parse(line))
    if(result)return result
   }
   if(done)throw new Error('stream')
  }
 }finally{reader.releaseLock()}
}
function sendQuestion(question,turns){
 if(!question.trim())return
 const job=new AbortController()
 const loading=()=>show('실시간 AI 상담','답변을<br>준비하고 있어요','요청은 한 번만 전송됩니다. 처음으로 돌아가면 현재 요청을 중단합니다.',mascot('노트북 앱에 연결하고 있어요.')+'<div class="answer-progress" role="progressbar" aria-label="응답 대기"></div>',2)
 go(loading)
 request=job
 let timerId,stage='local',status=0
 function notify(next){
  if(job.signal.aborted||stack.at(-1)!==loading)return
  clearTimeout(timerId)
  timerId=setTimeout(()=>job.abort('timeout'),120000)
  if(next){stage=next;panel.querySelector('h2').textContent=stages[next]}
 }
 notify()
 const recent=turns.filter(t=>t.result.contextQuestion!==null)
 const history=recent.slice(-5,-2).map(({q,result})=>({role:'user',content:result.contextQuestion||q}))
 history.push(...recent.slice(-2).flatMap(({q,result})=>[
  {role:'user',content:result.contextQuestion||q},
  {role:'assistant',content:result.answer.slice(0,8000)}
 ]))
 const topics=[...new Set(recent.flatMap(t=>(t.result.sources||[]).map(s=>s.title?.trim().slice(0,100)).filter(Boolean)))].slice(-12)
 const body=JSON.stringify({question,history,topics:topics.length?topics:undefined,sessionId:turns.at(-1)?.result.sessionId})
 const replace=view=>{
  if(stack.at(-1)!==loading)return
  clearTimeout(timerId)
  stack[stack.length-1]=view
  render()
 }
 fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json',Accept:'application/x-ndjson'},body,signal:job.signal})
 .then(async response=>{
  status=response.status
  const result=await readAnswer(response,notify)
  if(job.signal.aborted)return
  session=result.sessionId
  replace(()=>reply([...turns,{q:question,result}]))
 }).catch(error=>{
  if(job.signal.aborted&&job.signal.reason!=='timeout')return
  const code=job.signal.reason==='timeout'?'timeout':Object.hasOwn(problems,error.message)?error.message:error instanceof SyntaxError?'format':'network'
  replace(()=>{
   show('실시간 AI 상담','처리 상태를<br>확인해 주세요','진단 번호만 공유하셔도 됩니다. 입력 내용이나 팀 코드는 공유하지 마세요.',mascot('답변을 받지 못했어요.'),2)
   const msg=document.createElement('p')
   msg.textContent=problems[code]
   const diagnostic=document.createElement('div')
   diagnostic.className='box'
   diagnostic.textContent='진단 번호　'+code+' / '+stage+' / '+(status||'offline')
   panel.append(msg,diagnostic)
   if(code==='access')action('코드 다시 입력',()=>go(access))
   else action('다시 요청',()=>sendQuestion(question,turns))
  })
 }).finally(()=>clearTimeout(timerId))
}
function reply(turns){
 const {q,result}=turns.at(-1)
 const final=result.status==='responded'
 const question=turns.length>1&&turns.at(-2).result.status==='waiting_for_user'
  ?turns.at(-2).q+' · '+q:q
 const ids=new Set()
 if(final){
  const answer=compact(result.answer)
  services.forEach((name,i)=>{if(answer.includes(compact(name)))ids.add(i+1)})
  if(answer.includes('주민등록')){
   if(answer.includes('등본'))ids.add(1)
   if(answer.includes('초본'))ids.add(2)
  }
  for(const [id,entry] of Object.entries(welfareGraph)){
   if(entry.aliases.some(alias=>answer.includes(compact(alias))))ids.add(Number(id))
  }
 }
 responseView({question,final,title:final?'이음이 답변':'추가 확인이 필요합니다',
  answer:result.answer,options:result.options||[],documentIds:[...ids].slice(0,4),
  sources:[...result.sources||[],...result.laws||[]],submit:text=>sendQuestion(text,turns)})
}

Object.assign(consultation,{
 open:enterAgent,
 submit:q=>sendQuestion(q,[]),
 notice:'외부 AI로 전송됩니다. 개인정보는 입력하지 마세요.',
 reset:forget,
 cancel:()=>request?.abort()
})
