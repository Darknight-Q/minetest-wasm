const { WebSocketServer } = require('ws');
const dgram = require('dgram');
const crypto = require('crypto');
const http = require('http');
const https = require('https');
const net = require('net');
const { isAllowedDestination } = require('./target');

const MAGIC = 0x778B4CF6;
const HEADER = 24;
const passcodes = new Set();

// Only listen on this laptop, so nobody else on the network can use it.
const TARGET_SETTINGS_URL = process.env.TW_SERVER_TARGET_URL
  || 'http://127.0.0.1:8081/api/server-target';
const TARGET = { host: '10.200.109.88', port: 30000 };
let targetReady = false;
let targetConfigWarning = false;
let targetGeneration = 0;
let status = { online: false, ms: null };
function targetConfigError(message) {
  if (targetConfigWarning) return;
  targetConfigWarning = true;
  console.error('Could not load the game server target from Twijncraft:', message);
}
function refreshTarget() {
  let url;
  try {
    url = new URL(TARGET_SETTINGS_URL);
  } catch (error) {
    targetConfigError(error.message);
    return;
  }
  const client = url.protocol === 'https:' ? https : url.protocol === 'http:' ? http : null;
  if (!client) {
    targetConfigError('TW_SERVER_TARGET_URL must use HTTP or HTTPS.');
    return;
  }
  const request = client.get(url, (response) => {
    if (response.statusCode !== 200) {
      response.resume();
      targetConfigError(`settings endpoint returned HTTP ${response.statusCode}.`);
      return;
    }
    let body = '';
    response.setEncoding('utf8');
    response.on('data', (chunk) => { body += chunk; });
    response.on('end', () => {
      let config;
      try {
        config = JSON.parse(body);
      } catch (error) {
        targetConfigError(`settings endpoint returned invalid JSON: ${error.message}`);
        return;
      }
      if (
        !config
        || !net.isIPv4(config.host)
        || !Number.isInteger(config.port)
        || config.port < 1
        || config.port > 65535
      ) {
        targetConfigError('settings endpoint returned an invalid IPv4 address or port.');
        return;
      }
      const changed = TARGET.host !== config.host || TARGET.port !== config.port;
      const wasReady = targetReady;
      TARGET.host = config.host;
      TARGET.port = config.port;
      targetReady = true;
      targetConfigWarning = false;
      if (changed) {
        targetGeneration += 1;
        status = { online: false, ms: null };
      }
      if (!wasReady || changed) probe();
    });
  });
  request.setTimeout(3000, () => request.destroy(new Error('request timed out.')));
  request.on('error', (error) => targetConfigError(error.message));
}
function probe() {
  if (!targetReady) {
    status = { online: false, ms: null };
    return;
  }
  const generation = targetGeneration;
  const nm = Buffer.from('statuscheck');
  const body = Buffer.alloc(11 + nm.length);
  body.writeUInt16BE(2, 0); body[2] = 29; body.writeUInt16BE(0, 3);
  body.writeUInt16BE(37, 5); body.writeUInt16BE(46, 7);
  body.writeUInt16BE(nm.length, 9); nm.copy(body, 11);
  const pkt = Buffer.concat([Buffer.from([0x4f,0x45,0x74,0x03,0,0,0,3,0xff,0xdc,1]), body]);
  const sock = dgram.createSocket('udp4'); const t0 = Date.now(); let done = false;
  const fin = (ok) => {
    if (done) return;
    done = true;
    if (generation === targetGeneration) {
      status = { online: ok, ms: ok ? Date.now() - t0 : null };
    }
    try { sock.close(); } catch (e) {}
  };
  sock.on('message', () => fin(true)); sock.on('error', () => fin(false));
  sock.send(pkt, TARGET.port, TARGET.host, (e) => { if (e) fin(false); });
  setTimeout(() => fin(false), 2000);
}
refreshTarget();
setInterval(refreshTarget, 10000);
probe(); setInterval(probe, 10000);
const server = http.createServer((req, res) => {
  if (req.url === '/status') {
    res.writeHead(200, { 'content-type': 'application/json', 'cache-control': 'no-store',
      'access-control-allow-origin': '*', 'cross-origin-resource-policy': 'cross-origin' });
    res.end(JSON.stringify(status));
  } else { res.writeHead(404); res.end(); }
});
const wss = new WebSocketServer({ server });
server.listen(9000, '127.0.0.1');
console.log('Proxy listening on ws://localhost:9000');

wss.on('connection', (ws) => {
  let udp = null;

  ws.on('message', (data, isBinary) => {
    if (!udp) {
      // Handshake phase: text commands
      const msg = isBinary ? '' : data.toString();
      if (msg === 'NEWADDR') {
        const pass = crypto.randomBytes(8).toString('hex');
        const join = crypto.randomBytes(4).toString('hex');
        passcodes.add(pass);
        console.log('NEWADDR');
        ws.send(`ADDR 127.0.0.1 ${pass} ${join}`);
      } else if (msg.startsWith('BIND ')) {
        const parts = msg.split(' ');
        if (parts[2] !== 'UDP' || !passcodes.has(parts[1])) {
          console.log('BIND FAILED');
          ws.send('BIND FAILED');
          return;
        }
        const sock = dgram.createSocket('udp4');
        sock.on('error', (e) => { console.log('udp error', e.message); ws.close(); });
        sock.on('message', (pkt, rinfo) => {
          const out = Buffer.alloc(HEADER + pkt.length);
          out.writeUInt32BE(MAGIC, 0);
          out.writeUInt16BE(0xffff, 14);            // ::ffff: prefix
          const o = rinfo.address.split('.').map(Number);
          out[16] = o[0]; out[17] = o[1]; out[18] = o[2]; out[19] = o[3];
          out.writeUInt16BE(rinfo.port, 20);
          out.writeUInt16BE(pkt.length, 22);
          pkt.copy(out, HEADER);
          if (ws.readyState === ws.OPEN) ws.send(out, { binary: true });
        });
        sock.bind(0, '0.0.0.0', () => {
          udp = sock;
          console.log('BIND OK, local udp port', sock.address().port);
          ws.send('BIND OK');
        });
      } else if (msg.startsWith('PROXY ')) {
        ws.send('PROXY FAILED'); // TCP is not supported by this proxy
      }
      return;
    }

    // Data phase: encapsulated UDP packets from the browser
    if (!isBinary || data.length < HEADER || data.readUInt32BE(0) !== MAGIC) return;
    const ip = data.subarray(4, 20);
    const isV4 = ip.subarray(0, 10).every((b) => b === 0) && ip[10] === 0xff && ip[11] === 0xff;
    if (!isV4) return; // IPv6 not supported
    const host = `${ip[12]}.${ip[13]}.${ip[14]}.${ip[15]}`;
    const port = data.readUInt16BE(20);
    const len = data.readUInt16BE(22);
    if (!isAllowedDestination(host, port, TARGET, targetReady)) return;
    udp.send(data.subarray(HEADER, HEADER + len), port, host);
  });

  ws.on('close', () => { if (udp) udp.close(); });
});
