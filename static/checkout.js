let cart=[];
function loadCart(){try{const items=JSON.parse(localStorage.getItem('northstar_cart')||'[]');return Array.isArray(items)?items:[]}catch(e){return []}}
function money(value){return '$'+Number(value).toFixed(2)}
function renderOrder(){
 cart=loadCart();
 const target=document.getElementById('orderItems');
 if(!cart.length){target.innerHTML='<p>Your bag is empty. <a href="/shop">Return to the store</a>.</p>';document.getElementById('confirmButton').disabled=true;return}
 target.innerHTML=cart.map(item=>'<div class="order-row"><span>'+escapeHtml(item.name)+' <small>× '+Number(item.quantity)+'</small></span><strong>'+money(Number(item.price)*Number(item.quantity))+'</strong></div>').join('');
 document.getElementById('orderTotal').textContent=money(cart.reduce((sum,item)=>sum+Number(item.price)*Number(item.quantity),0));
}
function escapeHtml(value){return String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function showPopup(title,message,success=false){
 document.getElementById('modalTitle').textContent=title;document.getElementById('modalMessage').textContent=message;document.getElementById('modalButton').textContent=success?'Back to home':'Okay';document.getElementById('modalButton').onclick=()=>{closePopup();if(success)window.location.href='/shop'};document.getElementById('noticeModal').hidden=false;
}
function closePopup(){document.getElementById('noticeModal').hidden=true}
async function confirmOrder(){
 const button=document.getElementById('confirmButton');if(button.disabled)return;button.disabled=true;button.textContent='Confirming…';
 try{
  const response=await fetch('/api/checkout/confirm',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({items:cart})});
  const data=await response.json();if(!response.ok)throw new Error(data.error||'Your order could not be confirmed.');
  localStorage.removeItem('northstar_cart');showPopup('Congratulations!',data.message||'Your order has been confirmed.',true);
 }catch(error){showPopup('Order not completed',error.message||'Please return to the store and try again.');button.disabled=false;button.textContent='Confirm order';}
}
renderOrder();
