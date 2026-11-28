const catalog=[
{id:'vase',name:'Sculpted ceramic vase',category:'home',price:38,colour:'#b58e75',symbol:'V'},
{id:'lamp',name:'Soft glow table lamp',category:'home',price:64,colour:'#d5c29f',symbol:'L'},
{id:'notebook',name:'Everyday notes',category:'desk',price:16,colour:'#82927d',symbol:'N'},
{id:'pen',name:'Brass detail pen',category:'desk',price:22,colour:'#8e9da0',symbol:'P'},
{id:'tote',name:'Market day tote',category:'carry',price:28,colour:'#b7aa8e',symbol:'T'},
{id:'bottle',name:'Trail water bottle',category:'carry',price:32,colour:'#718b80',symbol:'B'},
{id:'tray',name:'Catch-all tray',category:'home',price:24,colour:'#c49c82',symbol:'C'},
{id:'organiser',name:'Desk organiser',category:'desk',price:30,colour:'#9c9a83',symbol:'O'}
];
let flags={};let activeFilter='all';let cart=0;let searchTerm='';let toastTimer=null;let checkoutAttempt=0;
async function track(eventName,feature,success=true,metadata={}){try{await fetch('/api/events',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({event_name:eventName,feature_name:feature,success,value:1,metadata:{source:'demo_store',...metadata}})});}catch(e){}}
function renderProducts(items){items=items.filter(p=>(activeFilter==='all'||p.category===activeFilter)&&p.name.toLowerCase().includes(searchTerm));document.getElementById('productGrid').innerHTML=items.length?items.map(p=>'<article class="product"><div class="product-art" style="background:'+p.colour+'"><span>'+p.symbol+'</span></div><h3>'+p.name+'</h3><p>Thoughtful design · '+p.category+'</p><div class="product-bottom"><strong>$'+p.price.toFixed(2)+'</strong><button class="add" onclick="addToBag(\''+p.id+'\')">Add to bag +</button></div></article>').join(''):'<p class="empty-state">No products match your search.</p>';}
function applyFilter(){renderProducts(catalog);document.querySelectorAll('.filter').forEach(b=>b.classList.toggle('active',b.dataset.filter===activeFilter));track('filter_used','product_filters',true,{filter:activeFilter});}
document.querySelectorAll('.filter').forEach(b=>b.addEventListener('click',()=>{activeFilter=b.dataset.filter;applyFilter();}));
function addToBag(id){cart++;document.getElementById('cartCount').textContent=cart;let p=catalog.find(x=>x.id===id);track('product_added_to_bag','shopping_bag',true,{product:id});notify(p.name+' added to your bag.');}
function showRecommended(){let picks=[catalog[0],catalog[2],catalog[4]];renderProducts(picks);document.getElementById('products').scrollIntoView();track('recommendations_viewed','ai_recommendations');}
async function checkout(){
 if(!cart){notify('Add an item to your bag before checkout.');return;}
 // Re-read the flag at checkout time so an already-open storefront follows an approved rollback.
 try{
  const flagResponse=await fetch('/api/flagsmith/flags');
  const flagData=await flagResponse.json();
  if(!flagResponse.ok||!flagData.configured)throw new Error('Feature flags unavailable');
  const checkoutFlag=flagData.flags.find(item=>item.name==='new_checkout');
  if(checkoutFlag)flags.new_checkout=checkoutFlag.enabled;
  document.getElementById('checkoutFlag').textContent='Checkout experience: '+(flags.new_checkout?'v2.0':'v1.0');
 }catch(error){notify('Checkout is temporarily unavailable. Please try again.');return;}
 const version=flags.new_checkout?'v2.0':'v1.0';checkoutAttempt++;
 // v2.0 intentionally contains a repeatable demo validation regression (three in five attempts).
 const failed=version==='v2.0'&&[1,2,3].includes(checkoutAttempt%5);
 await track(failed?'checkout_failed':'checkout_completed','checkout',!failed,{
  cart_items:cart,feature_version:version,release_id:version==='v2.0'?'checkout-release-2.0':'checkout-release-1.0',
  simulated:true,error_code:failed?'CHECKOUT_VALIDATION_ERROR':undefined
 });
 if(failed){notify('We couldn’t complete your order. Please try again.');return;}
 notify('Checkout successful — your demo order is complete.');
 cart=0;document.getElementById('cartCount').textContent='0';
}
function notify(message){const el=document.getElementById('toast');el.textContent=message;el.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove('show'),3200);}
async function init(){renderProducts(catalog);try{const res=await fetch('/api/flagsmith/flags');const data=await res.json();if(!res.ok||!data.configured)throw new Error(data.error||'Flag service unavailable');data.flags.forEach(f=>flags[f.name]=f.enabled);document.getElementById('flagStatus').textContent='Live feature flags connected';document.getElementById('discountBanner').hidden=!flags.discount_banner;document.getElementById('filterBar').hidden=!flags.product_filters;document.getElementById('recommendations').hidden=!flags.ai_recommendations;document.getElementById('checkoutFlag').textContent='Checkout experience: '+(flags.new_checkout?'v2.0':'v1.0');document.getElementById('checkoutCopy').textContent=flags.new_checkout?'You are viewing our latest checkout experience.':'A smooth, simple checkout experience.';track('storefront_opened','storefront');}catch(e){document.getElementById('flagStatus').textContent='Feature flags unavailable — '+e.message;notify('Storefront loaded, but live feature flags could not be reached.');}}
document.getElementById('productSearch')?.addEventListener('input',e=>{searchTerm=e.target.value.toLowerCase();renderProducts(catalog);});

init();