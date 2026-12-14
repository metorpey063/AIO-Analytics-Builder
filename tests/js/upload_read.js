// Reads a file with the Cloud data app runtime's upload reader and prints {headers, rows} as JSON.
// Optional: a JSON file of {qRows, qFields, o, filters} to also print the blend. Used by tests/test_dataapps.py.
//   node tests/js/upload_read.js <aio.js> <file> [blend.json]
'use strict';
const fs = require('fs');
const path = require('path');

global.window = global;
require(path.resolve(process.argv[2]));
const file = process.argv[3];
const buf = fs.readFileSync(file);
const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);

window.AIO._readTable(path.basename(file), ab).then((t) => {
  const out = { table: t };
  if (process.argv[4]) {
    const b = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));
    const res = window.AIO._blend(t, b.qRows, b.qFields, b.o, b.filters || {});
    delete res.byNorm;
    out.blend = res;
  }
  process.stdout.write(JSON.stringify(out));
}, (e) => {
  process.stdout.write(JSON.stringify({ error: e.message }));
});
