import { WebSocketServer, WebSocket } from 'ws';
import { createRedisSubscriber } from './redis-subscriber';

const PORT = parseInt(process.env.WS_PORT || '3001', 10);

interface Client {
  ws: WebSocket;
  subscriptions: Set<string>;
}

const clients = new Map<WebSocket, Client>();

export function startWebSocketServer() {
  const wss = new WebSocketServer({ port: PORT });

  wss.on('connection', (ws) => {
    const client: Client = { ws, subscriptions: new Set() };
    clients.set(ws, client);

    ws.send(JSON.stringify({ type: 'connected', client_id: generateId() }));

    ws.on('message', (raw) => {
      try {
        const msg = JSON.parse(raw.toString());
        handleClientMessage(client, msg);
      } catch (e) {
        ws.send(JSON.stringify({ type: 'error', message: 'invalid json' }));
      }
    });

    ws.on('close', () => {
      clients.delete(ws);
    });
  });

  // Redis 订阅
  const subscriber = createRedisSubscriber();
  subscriber.on('message', (channel: string, message: string) => {
    try {
      const event = JSON.parse(message);
      broadcast(event);
    } catch (e) {
      console.error('invalid redis message', message);
    }
  });
  subscriber.subscribe('bridge:events');

  console.log(`[bridge-gateway] WebSocket server listening on ws://localhost:${PORT}`);
  return wss;
}

function handleClientMessage(client: Client, msg: any) {
  const { action } = msg;

  if (action === 'subscribe' && msg.session_id) {
    client.subscriptions.add(msg.session_id);
    client.ws.send(JSON.stringify({ type: 'subscribed', session_id: msg.session_id }));
  } else if (action === 'unsubscribe' && msg.session_id) {
    client.subscriptions.delete(msg.session_id);
  } else if (action === 'ping') {
    client.ws.send(JSON.stringify({ type: 'pong' }));
  }
}

function broadcast(event: any) {
  const sessionId = event.session_id;
  const payload = JSON.stringify(event);

  for (const client of Array.from(clients.values())) {
    if (client.subscriptions.has(sessionId) || client.subscriptions.has('__all__')) {
      if (client.ws.readyState === WebSocket.OPEN) {
        client.ws.send(payload);
      }
    }
  }
}

function generateId() {
  return Math.random().toString(36).substring(2, 10);
}
