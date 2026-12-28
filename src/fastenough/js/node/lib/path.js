// Node's `path` module, choosing POSIX or Win32 from the host platform.
'use strict';

const host = internalBinding('host');

module.exports =
  host.platform === 'win32' ? require('path/win32') : require('path/posix');
