import { startWebSocketServer } from './server/websocket';

const PORT = parseInt(process.env.WS_PORT || '3001', 10);

startWebSocketServer();

console.log(`[bridge-gateway] WebSocket server running on ws://localhost:${PORT}`);
