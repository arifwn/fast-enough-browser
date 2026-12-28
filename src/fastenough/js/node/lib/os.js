// Node's `os` module.
'use strict';

const { codes } = require('internal/errors');
const binding = internalBinding('os');
const host = internalBinding('host');

const { EOL, constants, devNull } = binding;

function arch() {
  return binding.arch;
}

function platform() {
  return host.platform;
}

function type() {
  return binding.type;
}

function release() {
  return binding.release;
}

function version() {
  return binding.version;
}

function machine() {
  return binding.machine;
}

function endianness() {
  return binding.endianness;
}

function homedir() {
  return binding.homedir();
}

function tmpdir() {
  return binding.tmpdir();
}

function hostname() {
  return binding.hostname();
}

function cpus() {
  return binding.cpus();
}

function availableParallelism() {
  return binding.availableParallelism();
}

function totalmem() {
  return binding.totalmem();
}

function freemem() {
  return binding.freemem();
}

function uptime() {
  return binding.uptime();
}

function loadavg() {
  return binding.loadavg();
}

function networkInterfaces() {
  return {};
}

function userInfo(options) {
  let encoding = 'utf8';
  if (options !== undefined) {
    if (options === null || typeof options !== 'object') {
      throw new codes.ERR_INVALID_ARG_TYPE('options', 'object', options);
    }
    if (options.encoding !== undefined) {
      if (typeof options.encoding !== 'string') {
        throw new codes.ERR_INVALID_ARG_TYPE(
          'options.encoding',
          'string',
          options.encoding
        );
      }
      encoding = options.encoding;
    }
  }
  const info = binding.userInfo();
  if (encoding === 'buffer') {
    const { Buffer } = require('buffer');
    return {
      uid: info.uid,
      gid: info.gid,
      username: Buffer.from(info.username),
      homedir: Buffer.from(info.homedir),
      shell: info.shell === null ? null : Buffer.from(info.shell),
    };
  }
  return info;
}

module.exports = {
  EOL,
  arch,
  availableParallelism,
  constants,
  cpus,
  devNull,
  endianness,
  freemem,
  homedir,
  hostname,
  loadavg,
  machine,
  networkInterfaces,
  platform,
  release,
  tmpdir,
  totalmem,
  type,
  uptime,
  userInfo,
  version,
};
