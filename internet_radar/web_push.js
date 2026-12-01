(() => {
  'use strict';
  const toggle = document.getElementById('push-toggle');
  const test = document.getElementById('push-test');
  const status = document.getElementById('push-feedback');
  const keyName = 'blackout-radar-push-token';
  let registration, config, active = false, busy = false;
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  if (ios) document.getElementById('push-controls-ios').append(document.getElementById('push-controls'));
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  const translate = text => window.RadarI18n?.t(text) || text;
  const message = text => { status.textContent = translate(text); };
  const buttons = () => {
    toggle.textContent = translate(active ? 'Desativar neste dispositivo' : 'Ativar neste dispositivo');
    toggle.disabled = busy || !registration || !config?.enabled;
    test.disabled = busy || !active;
  };
  function decode(value) {
    return Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - value.length % 4) % 4)), c => c.charCodeAt(0));
  }
  function token() {
    let value = localStorage.getItem(keyName);
    if (!value) {
      value = btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
      localStorage.setItem(keyName, value);
    }
    return value;
  }
  async function post(action, data) {
    const response = await fetch(`/api/push/${action}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'blackout-radar' },
      body: JSON.stringify({ token: token(), ...data })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Não foi possível salvar a inscrição.');
    return result;
  }
  toggle.addEventListener('click', async () => {
    if (busy) return;
    busy = true;
    // Request directly inside the user gesture, before asynchronous operations (iOS).
    try {
      const permission = active ? null : Notification.requestPermission();
      buttons();
      let subscription = await registration.pushManager.getSubscription();
      if (active) {
        await post('unsubscribe', {});
        if (subscription) await subscription.unsubscribe();
        active = false;
        registration.active?.postMessage({ type: 'RADAR_PUSH_CONFIG', value: null });
        message('Notificações desativadas neste dispositivo.');
      } else {
        if (await permission !== 'granted') throw new Error('Permissão não concedida. Confira as notificações nas configurações do navegador.');
        if (subscription) await subscription.unsubscribe();
        subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: decode(config.public_key) });
        await post('subscribe', { subscription: subscription.toJSON() });
        active = true;
        registration.active?.postMessage({ type: 'RADAR_PUSH_CONFIG', value: { token: token(), public_key: config.public_key } });
        message('Ativo neste dispositivo. Use “Enviar teste” para verificar a entrega com o site fechado.');
      }
    } catch (error) { message(error.message || 'Falha ao ativar notificações. Tente novamente.'); }
    finally { busy = false; buttons(); }
  });
  test.addEventListener('click', async () => {
    busy = true; buttons();
    try { await post('test', {}); message('Teste colocado na fila. A entrega depende da conexão e das permissões do aparelho.'); }
    catch (error) { message(error.message); }
    finally { busy = false; buttons(); }
  });
  (async () => {
    if (ios && !standalone) {
      message('No iPhone/iPad (iOS 16.4 ou superior): Compartilhar → Adicionar à Tela de Início. Abra pelo ícone e ative as notificações aqui.');
      return;
    }
    if (!isSecureContext || !('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) {
      message('Web Push indisponível neste navegador. No Windows, você também pode usar o cliente portátil.');
      return;
    }
    try {
      config = await (await fetch('/api/push/status')).json();
      if (!config.enabled) { message('Web Push temporariamente indisponível no servidor.'); return; }
      await navigator.serviceWorker.register('/sw.js', { scope: '/', updateViaCache: 'none' });
      registration = await navigator.serviceWorker.ready;
      const subscription = await registration.pushManager.getSubscription();
      if (subscription && localStorage.getItem(keyName) && Notification.permission === 'granted') {
        await post('subscribe', { subscription: subscription.toJSON() });
        active = true;
        registration.active?.postMessage({ type: 'RADAR_PUSH_CONFIG', value: { token: token(), public_key: config.public_key } });
      }
      message(active ? 'Ativo neste dispositivo, inclusive com o site fechado.' : 'Ative para receber novos alertas mesmo com o site fechado.');
      const id = new URLSearchParams(location.search).get('notification');
      if (/^\d+$/.test(id || '')) {
        const response = await fetch(`/api/notifications/feed?after=${Math.max(0, Number(id) - 1)}&limit=1`);
        const item = (await response.json()).items?.[0];
        if (item && String(item.notification_id) === id) {
          document.getElementById('notification-settings').open = true;
          message(`Alerta #${id}: ${item.title}. ${item.body}`);
        }
      }
    } catch (_) { message('Não foi possível verificar as notificações. Recarregue a página para tentar novamente.'); }
    finally { buttons(); }
  })();
})();
