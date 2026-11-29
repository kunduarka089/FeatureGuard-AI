let dashboardFeatures=[];
let monitorMode='manual';
let monitorBusy=false;
const shownAiReports=new Set();
const featureIcons={new_checkout:'▣',ai_recommendations:'✦',product_filters:'⌕'};

function escapeHtml(value){return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function percent(value){return value===null||value===undefined?'—':Number(value).toFixed(1)+'%'}
function chartMarkup(trend){
 if(!trend||!trend.length)return '<div class="chart-empty">No performance data collected yet</div>';
 const values=trend.map(item=>item.success?1:0),width=320,height=82,pad=7;
 const points=values.map((v,i)=>{
  const x=pad+(values.length===1?(width-2*pad)/2:i*(width-2*pad)/(values.length-1));
  const y=height-pad-v*(height-2*pad);
  return x.toFixed(1)+','+y.toFixed(1);
 }).join(' ');
 return '<svg class="sparkline" viewBox="0 0 320 82" preserveAspectRatio="none" role="img" aria-label="Success history graph">'+
 '<line class="chart-gridline" x1="0" y1="7" x2="320" y2="7"/><line class="chart-gridline" x1="0" y1="41" x2="320" y2="41"/><line class="chart-gridline" x1="0" y1="75" x2="320" y2="75"/>'+
 '<polyline class="chart-line" points="'+points+'"/>'+values.map((v,i)=>{const xy=points.split(' ')[i].split(',');return '<circle class="chart-point" cx="'+xy[0]+'" cy="'+xy[1]+'" r="2.8" style="fill:'+(v?'#65dfb2':'#ff8295')+'"/>'}).join('')+
 '</svg>';
}
function renderOverview(overview){
 document.getElementById('eventCount').textContent=overview.events_collected??0;
 document.getElementById('flagCount').textContent=overview.flags??0;
 document.getElementById('flagsOn').textContent=overview.flags_on??0;
 document.getElementById('successRate').textContent=percent(overview.success_rate);
 document.getElementById('failureCount').textContent=overview.total_failures??0;
 const rate=overview.events_collected?100*(overview.total_failures/overview.events_collected):0;
 document.getElementById('failureRate').textContent=rate.toFixed(1)+'% failure rate';
}
function renderFeatureControls(features){
 const target=document.getElementById('featureControls');
 target.innerHTML=features.map(feature=>'<article class="feature-control-card">'+
 '<div class="feature-card-top"><div><div class="feature-icon">'+featureIcons[feature.key]+'</div><h3>'+escapeHtml(feature.label)+'</h3><p>'+escapeHtml(feature.description)+'</p></div>'+
 '<label class="switch" title="Toggle '+escapeHtml(feature.label)+'"><input type="checkbox" '+(feature.enabled?'checked':'')+' onchange="toggleFeature(\''+escapeHtml(feature.key)+'\',this.checked,this)" aria-label="Turn '+escapeHtml(feature.label)+' '+(feature.enabled?'off':'on')+'"><span class="switch-track"></span></label></div>'+
 '<div class="feature-state"><i class="state-dot '+(feature.enabled?'on':'')+'"></i>'+ (feature.enabled?'ENABLED':'DISABLED')+'</div></article>').join('');
}
function performanceCard(feature){
 const status=feature.data_status==='empty'?'No events yet':feature.data_status==='sample'?'Synthetic sample data · intentionally poor':'Collected event data';
 const noteClass=feature.data_status==='empty'?'empty':feature.data_status==='sample'?'sample':'';
 return '<article class="performance-card"><div class="performance-top"><div><h3>'+escapeHtml(feature.label)+'</h3><div class="feature-subtitle">'+escapeHtml(feature.description)+'</div></div><span class="state-dot '+(feature.enabled?'on':'')+'" title="'+(feature.enabled?'Enabled':'Disabled')+'"></span></div>'+
 '<div class="rate-number">'+percent(feature.success_rate)+' <small>success</small></div>'+
 '<div class="chart-wrap">'+chartMarkup(feature.trend)+'</div>'+
 '<div class="performance-stats"><div><span>EVENTS</span><strong>'+feature.events+'</strong></div><div><span>FAILURES</span><strong>'+feature.failures+'</strong></div><div><span>AVG. VALUE</span><strong>'+(feature.average_value===null?'—':feature.average_value)+'</strong></div></div>'+
 '<div class="data-note '+noteClass+'">'+status+(feature.simulated_data?' · simulated':'')+'</div>'+
 (Object.keys(feature.error_codes||{}).length?'<div class="data-note">Errors: '+escapeHtml(Object.entries(feature.error_codes).map(([k,v])=>k+' ×'+v).join(', '))+'</div>':'')+'</article>';
}
function renderPerformance(features){
 document.getElementById('performanceGrid').innerHTML=features.map(performanceCard).join('');
}
async function refreshDashboard(){
 try{
  const response=await fetch('/api/features',{cache:'no-store'}),data=await response.json();
  if(!response.ok)throw new Error(data.error||'Could not load feature flags.');
  dashboardFeatures=data.features||[];
  renderOverview(data.overview);
  renderFeatureControls(dashboardFeatures);
  renderPerformance(dashboardFeatures);
  monitorMode=data.mode||monitorMode;
  setModeUI(monitorMode);
  document.getElementById('minimumEvents').textContent=(data.thresholds.minimum_events||5)+' events';
  document.getElementById('warningBenchmark').textContent=Math.round(data.thresholds.warning_failure_rate*100)+'%';
  document.getElementById('autoBenchmark').textContent=Math.round(data.thresholds.automatic_disable_failure_rate*100)+'%';
  document.getElementById('connectionStatus').textContent='Connected · live data';
 }catch(error){
  document.getElementById('connectionStatus').textContent='Connection issue';
  document.getElementById('featureControls').innerHTML='<div class="loading-card">'+escapeHtml(error.message)+'</div>';
 }
}
function setModeUI(mode){
 document.getElementById('manualMode').classList.toggle('active',mode==='manual');
 document.getElementById('automaticMode').classList.toggle('active',mode==='automatic');
 document.getElementById('modeDescription').textContent=mode==='automatic'
  ?'Automatic mode: AI investigates alerts and switches a feature OFF when its failure rate reaches the automatic benchmark.'
  :'Manual mode: AI investigates and asks for approval before switching a feature OFF.';
}
async function setMonitorMode(mode){
 try{
  const response=await fetch('/api/monitor/mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode})});
  const data=await response.json();if(!response.ok)throw new Error(data.error||'Could not change monitor mode.');
  monitorMode=data.mode;setModeUI(monitorMode);await scanMonitor();await refreshDashboard();
 }catch(error){document.getElementById('monitorStatus').textContent=error.message}
}
async function toggleFeature(flagName,enabled,control){
 control.disabled=true;
 try{
  const response=await fetch('/api/features/toggle',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({flag_name:flagName,enabled})});
  const data=await response.json();if(!response.ok)throw new Error(data.error||'Could not update feature.');
  await refreshDashboard();await scanMonitor();
 }catch(error){control.checked=!enabled;document.getElementById('monitorStatus').textContent=error.message;control.disabled=false}
}
function alertCard(alert){
 const errors=Object.entries(alert.error_codes||{}).map(([key,count])=>escapeHtml(key)+' ('+count+')').join(', ')||'No error code reported';
 const action=alert.automatic_action;
 const actionText=action?(action.success?(action.changed?'Automatic protection switched this feature OFF.':'Feature was already OFF.'):'Automatic action failed: '+escapeHtml(action.error)):'';
 return '<article class="monitor-alert-card"><div class="alert-title"><strong>'+escapeHtml(alert.feature_name)+'</strong><span class="severity">'+escapeHtml(alert.severity.toUpperCase())+'</span></div>'+
 '<p>'+escapeHtml(alert.message)+' Success rate: '+percent(alert.success_rate)+'.'+(alert.baseline&&alert.baseline.events?' Known-good checkout baseline: '+Math.round((alert.baseline.successes/alert.baseline.events)*100)+'% success ('+alert.baseline.events+' events).':'')+'</p><div class="chart-wrap">'+chartMarkup((dashboardFeatures.find(f=>f.key===alert.flag_name)||{}).trend)+'</div>'+
 '<p>Error signals: '+errors+'</p>'+(actionText?'<p>'+actionText+'</p>':'')+
 (alert.simulated_data?'<div class="data-note sample">Includes simulated demo data</div>':'')+'</article>';
}
async function scanMonitor(){
 if(monitorBusy)return;monitorBusy=true;
 try{
  const response=await fetch('/api/monitor/anomalies',{cache:'no-store'}),data=await response.json();
  if(!response.ok)throw new Error(data.error||'Monitor unavailable.');
  monitorMode=data.mode||monitorMode;setModeUI(monitorMode);
  document.getElementById('monitorStatus').textContent=data.message+' · checked just now';
  document.getElementById('monitorAlerts').innerHTML=(data.alerts||[]).map(alertCard).join('');
  if(monitorMode==='manual')renderRecommendations(data.alerts||[]);
  else document.getElementById('recommendationList').innerHTML='<div class="empty-state">Automatic mode is active. Features crossing the automatic-disable benchmark are switched OFF without waiting for approval.</div>';
  if(data.alerts&&data.alerts.length){
   const latest=data.alerts.filter(a=>a.ai_report&&a.ai_report.analysis);
   latest.forEach(a=>appendChatMessage(a.feature_name+': '+a.ai_report.analysis));
  }
 }catch(error){document.getElementById('monitorStatus').textContent=error.message}
 finally{monitorBusy=false}
}
function renderRecommendations(alerts){
 const target=document.getElementById('recommendationList');
 if(!alerts.length){target.innerHTML='<div class="empty-state">No pending recommendations. All monitored features are within the configured benchmark.</div>';return}
 target.innerHTML=alerts.map(alert=>{
  const feature=dashboardFeatures.find(f=>f.key===alert.flag_name)||{};
  const report=alert.ai_report&&alert.ai_report.analysis?alert.ai_report.analysis:'AI has detected a performance issue. Review the measured failure rate and error signals below.';
  const enabled=feature.enabled;
  return '<article class="recommendation-card" id="recommendation-'+escapeHtml(alert.flag_name)+'"><h3>'+escapeHtml(alert.feature_name)+' needs attention</h3>'+
   '<p>'+escapeHtml(report)+'</p><div class="recommendation-evidence"><div><span>SUCCESS RATE</span><strong>'+percent(alert.success_rate)+'</strong></div><div><span>EVENTS CHECKED</span><strong>'+alert.events+'</strong></div><div><span>FAILURES</span><strong>'+alert.failures+'</strong></div></div>'+
   '<div class="chart-wrap">'+chartMarkup(feature.trend)+'</div>'+
   '<p>Error signals: '+escapeHtml(Object.keys(alert.error_codes||{}).join(', ')||'No structured error codes')+'. '+(alert.simulated_data?'Some data is synthetic demo data.':'Based on collected events.')+'</p>'+
   (enabled?'<div class="recommendation-buttons"><button class="approve-button" onclick="approveRecommendation(\''+escapeHtml(alert.flag_name)+'\')">Approve · Turn OFF</button><button class="reject-button" onclick="rejectRecommendation(\''+escapeHtml(alert.flag_name)+'\')">Reject</button></div>':'<p class="data-note">This feature is already OFF. No approval action is needed.</p>')+'</article>';
 }).join('');
}
async function approveRecommendation(flagName){
 const feature=dashboardFeatures.find(f=>f.key===flagName);
 if(!feature||!feature.enabled)return;
 try{
  const request=await fetch('/api/rollback/request',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({feature_name:flagName,reason:'Approved AI recommendation after measured feature performance regression.'})});
  const prepared=await request.json();if(!request.ok)throw new Error(prepared.error||'Could not prepare approval.');
  const response=await fetch('/api/rollback/approve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({approval_id:prepared.approval_id})});
  const result=await response.json();if(!response.ok)throw new Error(result.error||'Feature could not be disabled.');
  appendChatMessage(result.message);await refreshDashboard();await scanMonitor();
 }catch(error){document.getElementById('monitorStatus').textContent=error.message}
}
async function rejectRecommendation(flagName){
 try{
  const response=await fetch('/api/rollback/reject',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({flag_name:flagName})});
  const data=await response.json();if(!response.ok)throw new Error(data.error||'Could not reject recommendation.');
  const card=document.getElementById('recommendation-'+flagName);
  if(card)card.innerHTML='<h3>Recommendation rejected</h3><p>'+escapeHtml(data.message)+'</p>';
 }catch(error){document.getElementById('monitorStatus').textContent=error.message}
}
function appendChatMessage(message){
 const target=document.getElementById('chatMessages');
 if(!target||!message)return;
 const p=document.createElement('p');p.className='chat-reply';p.textContent=message;
 target.appendChild(p);
}
function appendChatAnalysis(alert){
 const target=document.getElementById('chatMessages');
 if(!target)return;
 const feature=dashboardFeatures.find(item=>item.key===alert.flag_name)||{};
 const card=document.createElement('article');card.className='chat-chart';
 card.innerHTML='<strong>'+escapeHtml(alert.feature_name)+' · AI investigation</strong>'+
  '<div class="chat-reply">'+escapeHtml(alert.ai_report.analysis)+'</div>'+
  '<div class="chart-wrap">'+chartMarkup(feature.trend)+'</div>'+
  '<span>'+percent(alert.success_rate)+' success · '+alert.events+' events · '+alert.failures+' failures</span>';
 target.appendChild(card);
}
function renderChatOverview(features){
 const target=document.getElementById('chatMessages');
 const cards=features.map(f=>'<div class="chat-chart"><strong>'+escapeHtml(f.label)+'</strong><div class="chart-wrap">'+chartMarkup(f.trend)+'</div><span>'+percent(f.success_rate)+' success · '+f.events+' events</span></div>').join('');
 target.innerHTML='<p class="assistant-message">Feature overview generated from the collected telemetry.</p><div class="chat-chart-grid">'+cards+'</div>';
}
async function analyseAll(){
 const button=document.getElementById('analyseButton');button.disabled=true;button.textContent='Analysing…';
 try{
  await refreshDashboard();
  const response=await fetch('/api/ai/analyse',{method:'POST'}),data=await response.json();
  if(!response.ok)throw new Error(data.error||'AI analysis failed.');
  renderChatOverview(dashboardFeatures);
  appendChatMessage(data.analysis||data.message||'The AI could not produce a summary. Check the collected metrics.');
 }catch(error){appendChatMessage(error.message)}
 finally{button.disabled=false;button.textContent='Analyse all features ↗'}
}
async function sendChat(event){
 event.preventDefault();
 const input=document.getElementById('chatInput'),message=input.value.trim();if(!message)return;
 appendChatMessage('You: '+message);input.value='';
 try{
  const response=await fetch('/api/ai/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message})});
  const data=await response.json();if(!response.ok)throw new Error(data.error||'AI chat failed.');
  appendChatMessage(data.analysis||data.message||'No response received.');
 }catch(error){appendChatMessage(error.message)}
}
async function startDashboard(){
 await refreshDashboard();
 await scanMonitor();
}
startDashboard();
setInterval(async()=>{await refreshDashboard();await scanMonitor()},10000);
