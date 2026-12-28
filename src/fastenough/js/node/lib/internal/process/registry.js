// What console needs of process without loading it: the standard streams,
// once process has made them (a program may replace their `write`).
'use strict';

module.exports = { streams: {} };
