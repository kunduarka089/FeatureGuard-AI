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
let flags={};let activeFilter='all';let cartItems=loadCart();let searchTerm='';let toastTimer=null;let checkoutBusy=false;
function loadCart(){try{const value=JSON.parse(localStorage.getItem('northstar_cart')||'[]');return Array.isArray(value)?value:[]}catch(e){return []}}
function saveCart(){localStorage.setItem('northstar_cart',JSON.stringify(cartItems));document.getElementById('cartCount').textContent=cartItems.reduce((n,item)=>n+item.quantity,0)}
function renderProducts(items){items=items.filter(p=>(activeFilter==='all'||p.category===activeFilter)&&p.name.toLowerCase().includes(searchTerm));document.getElementById('productGrid').innerHTML=items.length?items.map(p=>'<article class="product"><div class="product-art" style="background:'+p.colour+'"><span>'+p.symbol+'</span></div><h3>'+p.name+'</h3><p>Thoughtful design · '+p.category+'</p><div class="product-bottom"><strong>$'+p.price.toFixed(2)+'</strong><button class="add" onclick="addToBag(\''+p.id+'\')">Add to bag +</button></div></article>').join(''):'<p class="empty-state">No products match your search.</p>';}
function applyFilter(){renderProducts(catalog);document.querySelectorAll('.filter').forEach(b=>b.classList.toggle('active',b.dataset.filter===activeFilter));track('filter_used','product_filters',true,{filter:activeFilter});}
document.querySelectorAll('.filter').forEach(b=>b.addEventListener('click',()=>{activeFilter=b.dataset.filter;applyFilter();}));
function addToBag(id){const product=catalog.find(x=>x.id===id);if(!product)return;const existing=cartItems.find(x=>x.id===id);if(existing)existing.quantity++;else cartItems.push({id:product.id,name:product.name,price:product.price,quantity:1});saveCart();notify(product.name+' added to your bag.');}
function showRecommended(){let picks=[catalog[0],catalog[2],catalog[4]];renderProducts(picks);document.getElementById('products').scrollIntoView();track('recommendations_viewed','ai_recommendations');}
async function track(eventName,feature,success=true,metadata={}){try{await fetch('/api/events',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({event_name:eventName,feature_name:feature,success,value:1,metadata:{source:'demo_store',...metadata}})});}catch(e){}}
function showPopup(title,message,buttonText='Okay'){
 const modal=document.getElementById('noticeModal');document.getElementById('modalTitle').textContent=title;document.getElementById('modalMessage').textContent=message;document.getElementById('modalButton').textContent=buttonText;modal.hidden=false;
}
function closePopup(){document.getElementById('noticeModal').hidden=true}
async function checkout(){
 if(checkoutBusy)return;
 if(!cartItems.length){showPopup('Your bag is empty','Add at least one item before continuing to checkout.');return;}
 checkoutBusy=true;const button=document.getElementById('checkoutButton');button.disabled=true;button.textContent='Checking…';
 try{
  const response=await fetch('/api/checkout/attempt',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({item_count:cartItems.reduce((n,item)=>n+item.quantity,0)})});
  const data=await response.json();
  if(response.status===409){showPopup('Checkout unavailable',data.error||'The new checkout could not complete your order.');return;}
  if(!response.ok)throw new Error(data.error||'Checkout could not be started.');
  window.location.href=data.redirect||'/checkout/confirm';
 }catch(error){showPopup('Something went wrong',error.message||'Please try again.');}
 finally{checkoutBusy=false;button.disabled=false;button.textContent='Continue to checkout';}
}
function notify(message){const el=document.getElementById('toast');el.textContent=message;el.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove('show'),2600);}
async function init(){renderProducts(catalog);saveCart();try{const res=await fetch('/api/flagsmith/flags');const data=await res.json();if(!res.ok||!data.configured)throw new Error(data.error||'Flag service unavailable');data.flags.forEach(f=>flags[f.name]=f.enabled);document.getElementById('flagStatus').textContent='Live feature flags connected';document.getElementById('discountBanner').hidden=!flags.discount_banner;document.getElementById('filterBar').hidden=!flags.product_filters;document.getElementById('recommendations').hidden=!flags.ai_recommendations;document.getElementById('checkoutFlag').textContent='Checkout experience: '+(flags.new_checkout?'v2.0 · updated':'v1.0 · stable');document.getElementById('checkoutCopy').textContent=flags.new_checkout?'The latest checkout experience is currently active.':'A smooth, simple checkout experience.'; }catch(e){document.getElementById('flagStatus').textContent='Feature flags unavailable — '+e.message;showPopup('Storefront connection issue','Live feature flags could not be reached. Please refresh and try again.');}}
document.getElementById('productSearch')?.addEventListener('input',e=>{searchTerm=e.target.value.toLowerCase();renderProducts(catalog);});
init();
