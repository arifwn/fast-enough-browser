// POSIX and Win32 implementations of Node's `path` module.
'use strict';

const { codes } = require('internal/errors');
const host = internalBinding('host');

const { isArray: ArrayIsArray } = Array;
const {
  charCodeAt: StringCharCodeAt,
  indexOf: StringIndexOf,
  lastIndexOf: StringLastIndexOf,
  slice: StringSlice,
  toLowerCase: StringToLowerCase,
} = String.prototype;
const { apply: ReflectApply } = Reflect;

const CHAR_DOT = 46;
const CHAR_FORWARD_SLASH = 47;
const CHAR_BACKWARD_SLASH = 92;
const CHAR_COLON = 58;
const CHAR_QUESTION_MARK = 63;

function validateString(value, name) {
  if (typeof value !== 'string') {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'string', value);
  }
}

function validateObject(value, name) {
  if (value === null || typeof value !== 'object' || ArrayIsArray(value)) {
    throw new codes.ERR_INVALID_ARG_TYPE(name, 'object', value);
  }
}

function isPosixPathSeparator(code) {
  return code === CHAR_FORWARD_SLASH;
}

function isPathSeparator(code) {
  return code === CHAR_FORWARD_SLASH || code === CHAR_BACKWARD_SLASH;
}

function isWindowsDeviceRoot(code) {
  return (code >= 65 && code <= 90) || (code >= 97 && code <= 122);
}

function codeAt(str, i) {
  return ReflectApply(StringCharCodeAt, str, [i]);
}

function sliceStr(str, start, end) {
  return ReflectApply(StringSlice, str, end === undefined ? [start] : [start, end]);
}

function normalizeString(path, allowAboveRoot, separator, isSep) {
  let res = '';
  let lastSegmentLength = 0;
  let lastSlash = -1;
  let dots = 0;
  let code = 0;

  for (let i = 0; i <= path.length; ++i) {
    if (i < path.length) {
      code = codeAt(path, i);
    } else if (isSep(code)) {
      break;
    } else {
      code = CHAR_FORWARD_SLASH;
    }

    if (isSep(code)) {
      if (lastSlash === i - 1 || dots === 1) {
        // NOOP
      } else if (dots === 2) {
        if (
          res.length < 2 ||
          lastSegmentLength !== 2 ||
          codeAt(res, res.length - 1) !== CHAR_DOT ||
          codeAt(res, res.length - 2) !== CHAR_DOT
        ) {
          if (res.length > 2) {
            const lastSlashIndex = ReflectApply(
              StringLastIndexOf,
              res,
              [separator]
            );
            if (lastSlashIndex === -1) {
              res = '';
              lastSegmentLength = 0;
            } else {
              res = sliceStr(res, 0, lastSlashIndex);
              lastSegmentLength =
                res.length -
                1 -
                ReflectApply(StringLastIndexOf, res, [separator]);
            }
            lastSlash = i;
            dots = 0;
            continue;
          } else if (res.length !== 0) {
            res = '';
            lastSegmentLength = 0;
            lastSlash = i;
            dots = 0;
            continue;
          }
        }
        if (allowAboveRoot) {
          res += res.length > 0 ? `${separator}..` : '..';
          lastSegmentLength = 2;
        }
      } else {
        if (res.length > 0) {
          res += `${separator}${sliceStr(path, lastSlash + 1, i)}`;
        } else {
          res = sliceStr(path, lastSlash + 1, i);
        }
        lastSegmentLength = i - lastSlash - 1;
      }
      lastSlash = i;
      dots = 0;
    } else if (code === CHAR_DOT && dots !== -1) {
      ++dots;
    } else {
      dots = -1;
    }
  }
  return res;
}

function formatExt(ext) {
  if (typeof ext !== 'string' || ext.length === 0) return '';
  return codeAt(ext, 0) === CHAR_DOT ? ext : `.${ext}`;
}

function _format(sep, pathObject) {
  validateObject(pathObject, 'pathObject');
  const dir = pathObject.dir || pathObject.root;
  const base =
    pathObject.base ||
    `${pathObject.name || ''}${formatExt(pathObject.ext)}`;
  if (!dir) {
    return base;
  }
  return dir === pathObject.root ? `${dir}${base}` : `${dir}${sep}${base}`;
}

// Win32 ----------------------------------------------------------------

const win32 = {
  resolve(...args) {
    let resolvedDevice = '';
    let resolvedTail = '';
    let resolvedAbsolute = false;

    for (let i = args.length - 1; i >= -1; i--) {
      let path;
      if (i >= 0) {
        path = args[i];
        validateString(path, `paths[${i}]`);
        if (path.length === 0) continue;
      } else if (resolvedDevice.length === 0) {
        path = host.cwd();
      } else {
        // On POSIX, Node has no per-drive =C: env vars and falls back to cwd.
        path = host.cwd();
        if (
          path === undefined ||
          (ReflectApply(StringToLowerCase, sliceStr(path, 0, 2), []) !==
            ReflectApply(StringToLowerCase, resolvedDevice, []) &&
            codeAt(path, 2) === CHAR_BACKWARD_SLASH)
        ) {
          path = `${resolvedDevice}\\`;
        }
      }

      const len = path.length;
      let rootEnd = 0;
      let device = '';
      let isAbsolute = false;
      const code = codeAt(path, 0);

      if (len === 1) {
        if (isPathSeparator(code)) {
          rootEnd = 1;
          isAbsolute = true;
        }
      } else if (isPathSeparator(code)) {
        isAbsolute = true;
        if (isPathSeparator(codeAt(path, 1))) {
          let j = 2;
          let last = j;
          while (j < len && !isPathSeparator(codeAt(path, j))) j++;
          if (j < len && j !== last) {
            const firstPart = sliceStr(path, last, j);
            last = j;
            while (j < len && isPathSeparator(codeAt(path, j))) j++;
            if (j < len && j !== last) {
              last = j;
              while (j < len && !isPathSeparator(codeAt(path, j))) j++;
              if (j === len || j !== last) {
                device = `\\\\${firstPart}\\${sliceStr(path, last, j)}`;
                rootEnd = j;
              }
            }
          }
        } else {
          rootEnd = 1;
        }
      } else if (isWindowsDeviceRoot(code) && codeAt(path, 1) === CHAR_COLON) {
        device = sliceStr(path, 0, 2);
        rootEnd = 2;
        if (len > 2 && isPathSeparator(codeAt(path, 2))) {
          isAbsolute = true;
          rootEnd = 3;
        }
      }

      if (device.length > 0) {
        if (resolvedDevice.length > 0) {
          if (
            ReflectApply(StringToLowerCase, device, []) !==
            ReflectApply(StringToLowerCase, resolvedDevice, [])
          ) {
            continue;
          }
        } else {
          resolvedDevice = device;
        }
      }

      if (resolvedAbsolute) {
        if (resolvedDevice.length > 0) break;
      } else {
        resolvedTail = `${sliceStr(path, rootEnd)}\\${resolvedTail}`;
        resolvedAbsolute = isAbsolute;
        if (isAbsolute && resolvedDevice.length > 0) break;
      }
    }

    resolvedTail = normalizeString(
      resolvedTail,
      !resolvedAbsolute,
      '\\',
      isPathSeparator
    );

    return resolvedAbsolute
      ? `${resolvedDevice}\\${resolvedTail}`
      : `${resolvedDevice}${resolvedTail}` || '.';
  },

  normalize(path) {
    validateString(path, 'path');
    const len = path.length;
    if (len === 0) return '.';

    let rootEnd = 0;
    let device;
    let isAbsolute = false;
    const code = codeAt(path, 0);

    if (len === 1) {
      return isPosixPathSeparator(code) ? '\\' : path;
    }
    if (isPathSeparator(code)) {
      isAbsolute = true;
      if (isPathSeparator(codeAt(path, 1))) {
        let j = 2;
        let last = j;
        while (j < len && !isPathSeparator(codeAt(path, j))) j++;
        if (j < len && j !== last) {
          const firstPart = sliceStr(path, last, j);
          last = j;
          while (j < len && isPathSeparator(codeAt(path, j))) j++;
          if (j < len && j !== last) {
            last = j;
            while (j < len && !isPathSeparator(codeAt(path, j))) j++;
            if (j === len) {
              return `\\\\${firstPart}\\${sliceStr(path, last)}\\`;
            }
            if (j !== last) {
              device = `\\\\${firstPart}\\${sliceStr(path, last, j)}`;
              rootEnd = j;
            }
          }
        }
      } else {
        rootEnd = 1;
      }
    } else if (isWindowsDeviceRoot(code) && codeAt(path, 1) === CHAR_COLON) {
      device = sliceStr(path, 0, 2);
      rootEnd = 2;
      if (len > 2 && isPathSeparator(codeAt(path, 2))) {
        isAbsolute = true;
        rootEnd = 3;
      }
    }

    let tail =
      rootEnd < len
        ? normalizeString(
            sliceStr(path, rootEnd),
            !isAbsolute,
            '\\',
            isPathSeparator
          )
        : '';
    if (tail.length === 0 && !isAbsolute) tail = '.';
    if (tail.length > 0 && isPathSeparator(codeAt(path, len - 1))) {
      tail += '\\';
    }
    if (device === undefined) {
      return isAbsolute ? `\\${tail}` : tail;
    }
    return isAbsolute ? `${device}\\${tail}` : `${device}${tail}`;
  },

  isAbsolute(path) {
    validateString(path, 'path');
    const len = path.length;
    if (len === 0) return false;
    const code = codeAt(path, 0);
    return (
      isPathSeparator(code) ||
      (len > 2 &&
        isWindowsDeviceRoot(code) &&
        codeAt(path, 1) === CHAR_COLON &&
        isPathSeparator(codeAt(path, 2)))
    );
  },

  join(...args) {
    if (args.length === 0) return '.';
    let joined;
    let firstPart;
    for (let i = 0; i < args.length; ++i) {
      const arg = args[i];
      validateString(arg, 'path');
      if (arg.length > 0) {
        if (joined === undefined) {
          joined = firstPart = arg;
        } else {
          joined += `\\${arg}`;
        }
      }
    }
    if (joined === undefined) return '.';

    let needsReplace = true;
    let slashCount = 0;
    if (isPathSeparator(codeAt(firstPart, 0))) {
      ++slashCount;
      const firstLen = firstPart.length;
      if (firstLen > 1 && isPathSeparator(codeAt(firstPart, 1))) {
        ++slashCount;
        if (firstLen > 2) {
          if (isPathSeparator(codeAt(firstPart, 2))) {
            ++slashCount;
          } else {
            needsReplace = false;
          }
        }
      }
    }
    if (needsReplace) {
      while (slashCount < joined.length && isPathSeparator(codeAt(joined, slashCount))) {
        slashCount++;
      }
      if (slashCount >= 2) {
        joined = `\\${sliceStr(joined, slashCount)}`;
      }
    }
    return win32.normalize(joined);
  },

  relative(from, to) {
    validateString(from, 'from');
    validateString(to, 'to');
    if (from === to) return '';

    const fromOrig = win32.resolve(from);
    const toOrig = win32.resolve(to);
    if (fromOrig === toOrig) return '';

    const fromLower = ReflectApply(StringToLowerCase, fromOrig, []);
    const toLower = ReflectApply(StringToLowerCase, toOrig, []);
    if (fromLower === toLower) return '';

    let fromStart = 0;
    while (fromStart < fromLower.length && codeAt(fromLower, fromStart) === CHAR_BACKWARD_SLASH) {
      fromStart++;
    }
    let fromEnd = fromLower.length;
    while (fromEnd - 1 > fromStart && codeAt(fromLower, fromEnd - 1) === CHAR_BACKWARD_SLASH) {
      fromEnd--;
    }
    const fromLen = fromEnd - fromStart;

    let toStart = 0;
    while (toStart < toLower.length && codeAt(toLower, toStart) === CHAR_BACKWARD_SLASH) {
      toStart++;
    }
    let toEnd = toLower.length;
    while (toEnd - 1 > toStart && codeAt(toLower, toEnd - 1) === CHAR_BACKWARD_SLASH) {
      toEnd--;
    }
    const toLen = toEnd - toStart;

    const length = fromLen < toLen ? fromLen : toLen;
    let lastCommonSep = -1;
    let i = 0;
    for (; i < length; i++) {
      const fromCode = codeAt(fromLower, fromStart + i);
      if (fromCode !== codeAt(toLower, toStart + i)) break;
      if (fromCode === CHAR_BACKWARD_SLASH) lastCommonSep = i;
    }

    if (i !== length) {
      if (lastCommonSep === -1) return toOrig;
    } else {
      if (toLen > length) {
        if (codeAt(toLower, toStart + i) === CHAR_BACKWARD_SLASH) {
          return sliceStr(toOrig, toStart + i + 1);
        }
        if (i === 2) {
          return sliceStr(toOrig, toStart + i);
        }
      }
      if (fromLen > length) {
        if (codeAt(fromLower, fromStart + i) === CHAR_BACKWARD_SLASH) {
          lastCommonSep = i;
        } else if (i === 2) {
          lastCommonSep = 3;
        }
      }
      if (lastCommonSep === -1) lastCommonSep = 0;
    }

    let out = '';
    for (i = fromStart + lastCommonSep + 1; i <= fromEnd; ++i) {
      if (i === fromEnd || codeAt(fromLower, i) === CHAR_BACKWARD_SLASH) {
        out += out.length === 0 ? '..' : '\\..';
      }
    }

    toStart += lastCommonSep;
    if (out.length > 0) {
      return `${out}${sliceStr(toOrig, toStart, toEnd)}`;
    }
    if (codeAt(toOrig, toStart) === CHAR_BACKWARD_SLASH) ++toStart;
    return sliceStr(toOrig, toStart, toEnd);
  },

  toNamespacedPath(path) {
    if (typeof path !== 'string') return path;
    if (path.length === 0) return '';
    const resolvedPath = win32.resolve(path);
    if (resolvedPath.length <= 2) return path;

    if (codeAt(resolvedPath, 0) === CHAR_BACKWARD_SLASH) {
      if (codeAt(resolvedPath, 1) === CHAR_BACKWARD_SLASH) {
        const code = codeAt(resolvedPath, 2);
        if (code !== CHAR_QUESTION_MARK && code !== CHAR_DOT) {
          return `\\\\?\\UNC\\${sliceStr(resolvedPath, 2)}`;
        }
      }
    } else if (
      isWindowsDeviceRoot(codeAt(resolvedPath, 0)) &&
      codeAt(resolvedPath, 1) === CHAR_COLON &&
      codeAt(resolvedPath, 2) === CHAR_BACKWARD_SLASH
    ) {
      return `\\\\?\\${resolvedPath}`;
    }
    return resolvedPath;
  },

  dirname(path) {
    validateString(path, 'path');
    const len = path.length;
    if (len === 0) return '.';
    let rootEnd = -1;
    let offset = 0;
    const code = codeAt(path, 0);

    if (len === 1) {
      return isPathSeparator(code) ? path : '.';
    }
    if (isPathSeparator(code)) {
      rootEnd = offset = 1;
      if (isPathSeparator(codeAt(path, 1))) {
        let j = 2;
        let last = j;
        while (j < len && !isPathSeparator(codeAt(path, j))) j++;
        if (j < len && j !== last) {
          last = j;
          while (j < len && isPathSeparator(codeAt(path, j))) j++;
          if (j < len && j !== last) {
            last = j;
            while (j < len && !isPathSeparator(codeAt(path, j))) j++;
            if (j === len) return path;
            if (j !== last) {
              rootEnd = offset = j + 1;
            }
          }
        }
      }
    } else if (isWindowsDeviceRoot(code) && codeAt(path, 1) === CHAR_COLON) {
      rootEnd = len > 2 && isPathSeparator(codeAt(path, 2)) ? 3 : 2;
      offset = rootEnd;
    }

    let end = -1;
    let matchedSlash = true;
    for (let i = len - 1; i >= offset; --i) {
      if (isPathSeparator(codeAt(path, i))) {
        if (!matchedSlash) {
          end = i;
          break;
        }
      } else {
        matchedSlash = false;
      }
    }

    if (end === -1) {
      if (rootEnd === -1) return '.';
      return sliceStr(path, 0, rootEnd);
    }
    return sliceStr(path, 0, end);
  },

  basename(path, suffix) {
    if (suffix !== undefined) validateString(suffix, 'suffix');
    validateString(path, 'path');

    let start = 0;
    let end = -1;
    let matchedSlash = true;

    if (
      path.length >= 2 &&
      isWindowsDeviceRoot(codeAt(path, 0)) &&
      codeAt(path, 1) === CHAR_COLON
    ) {
      start = 2;
    }

    if (suffix !== undefined && suffix.length > 0 && suffix.length <= path.length) {
      if (suffix === path) return '';
      let extIdx = suffix.length - 1;
      let firstNonSlashEnd = -1;
      for (let i = path.length - 1; i >= start; --i) {
        const code = codeAt(path, i);
        if (isPathSeparator(code)) {
          if (!matchedSlash) {
            start = i + 1;
            break;
          }
        } else {
          if (firstNonSlashEnd === -1) {
            matchedSlash = false;
            firstNonSlashEnd = i + 1;
          }
          if (extIdx >= 0) {
            if (code === codeAt(suffix, extIdx)) {
              if (--extIdx === -1) {
                end = i;
              }
            } else {
              extIdx = -1;
              end = firstNonSlashEnd;
            }
          }
        }
      }
      if (start === end) return '';
      if (end === -1) end = path.length;
      return sliceStr(path, start, end);
    }

    for (let i = path.length - 1; i >= start; --i) {
      if (isPathSeparator(codeAt(path, i))) {
        if (!matchedSlash) {
          start = i + 1;
          break;
        }
      } else if (end === -1) {
        matchedSlash = false;
        end = i + 1;
      }
    }
    if (end === -1) return '';
    return sliceStr(path, start, end);
  },

  extname(path) {
    validateString(path, 'path');
    let start = 0;
    let startDot = -1;
    let startPart = 0;
    let end = -1;
    let matchedSlash = true;
    let preDotState = 0;

    if (
      path.length >= 2 &&
      codeAt(path, 1) === CHAR_COLON &&
      isWindowsDeviceRoot(codeAt(path, 0))
    ) {
      start = startPart = 2;
    }

    for (let i = path.length - 1; i >= start; --i) {
      const code = codeAt(path, i);
      if (isPathSeparator(code)) {
        if (!matchedSlash) {
          startPart = i + 1;
          break;
        }
        continue;
      }
      if (end === -1) {
        matchedSlash = false;
        end = i + 1;
      }
      if (code === CHAR_DOT) {
        if (startDot === -1) startDot = i;
        else if (preDotState !== 1) preDotState = 1;
      } else if (startDot !== -1) {
        preDotState = -1;
      }
    }

    if (
      startDot === -1 ||
      end === -1 ||
      preDotState === 0 ||
      (preDotState === 1 && startDot === end - 1 && startDot === startPart + 1)
    ) {
      return '';
    }
    return sliceStr(path, startDot, end);
  },

  format(pathObject) {
    return _format('\\', pathObject);
  },

  parse(path) {
    validateString(path, 'path');
    const ret = { root: '', dir: '', base: '', ext: '', name: '' };
    if (path.length === 0) return ret;

    const len = path.length;
    let rootEnd = 0;
    let code = codeAt(path, 0);

    if (len === 1) {
      if (isPathSeparator(code)) {
        ret.root = ret.dir = path;
        return ret;
      }
      ret.base = ret.name = path;
      return ret;
    }

    if (isPathSeparator(code)) {
      rootEnd = 1;
      if (isPathSeparator(codeAt(path, 1))) {
        let j = 2;
        let last = j;
        while (j < len && !isPathSeparator(codeAt(path, j))) j++;
        if (j < len && j !== last) {
          last = j;
          while (j < len && isPathSeparator(codeAt(path, j))) j++;
          if (j < len && j !== last) {
            last = j;
            while (j < len && !isPathSeparator(codeAt(path, j))) j++;
            if (j === len) {
              rootEnd = j;
            } else if (j !== last) {
              rootEnd = j + 1;
            }
          }
        }
      }
    } else if (isWindowsDeviceRoot(code) && codeAt(path, 1) === CHAR_COLON) {
      if (len <= 2) {
        ret.root = ret.dir = path;
        return ret;
      }
      rootEnd = 2;
      if (isPathSeparator(codeAt(path, 2))) {
        if (len === 3) {
          ret.root = ret.dir = path;
          return ret;
        }
        rootEnd = 3;
      }
    }

    if (rootEnd > 0) ret.root = sliceStr(path, 0, rootEnd);

    let startDot = -1;
    let startPart = rootEnd;
    let end = -1;
    let matchedSlash = true;
    let i = path.length - 1;
    let preDotState = 0;

    for (; i >= rootEnd; --i) {
      code = codeAt(path, i);
      if (isPathSeparator(code)) {
        if (!matchedSlash) {
          startPart = i + 1;
          break;
        }
        continue;
      }
      if (end === -1) {
        matchedSlash = false;
        end = i + 1;
      }
      if (code === CHAR_DOT) {
        if (startDot === -1) startDot = i;
        else if (preDotState !== 1) preDotState = 1;
      } else if (startDot !== -1) {
        preDotState = -1;
      }
    }

    if (end !== -1) {
      if (
        startDot === -1 ||
        preDotState === 0 ||
        (preDotState === 1 && startDot === end - 1 && startDot === startPart + 1)
      ) {
        ret.base = ret.name = sliceStr(path, startPart, end);
      } else {
        ret.name = sliceStr(path, startPart, startDot);
        ret.base = sliceStr(path, startPart, end);
        ret.ext = sliceStr(path, startDot, end);
      }
    }

    if (startPart > 0 && startPart !== rootEnd) {
      ret.dir = sliceStr(path, 0, startPart - 1);
    } else {
      ret.dir = ret.root;
    }
    return ret;
  },

  sep: '\\',
  delimiter: ';',
  win32: null,
  posix: null,
};

win32._makeLong = win32.toNamespacedPath;

// POSIX ----------------------------------------------------------------

const posix = {
  resolve(...args) {
    let resolvedPath = '';
    let resolvedAbsolute = false;

    for (let i = args.length - 1; i >= -1 && !resolvedAbsolute; i--) {
      const path = i >= 0 ? args[i] : host.cwd();
      validateString(path, `paths[${i}]`);
      if (path.length === 0) continue;
      resolvedPath = `${path}/${resolvedPath}`;
      resolvedAbsolute = codeAt(path, 0) === CHAR_FORWARD_SLASH;
    }

    resolvedPath = normalizeString(
      resolvedPath,
      !resolvedAbsolute,
      '/',
      isPosixPathSeparator
    );

    if (resolvedAbsolute) {
      return `/${resolvedPath}`;
    }
    return resolvedPath.length > 0 ? resolvedPath : '.';
  },

  normalize(path) {
    validateString(path, 'path');
    if (path.length === 0) return '.';

    const isAbsolute = codeAt(path, 0) === CHAR_FORWARD_SLASH;
    const trailingSeparator =
      codeAt(path, path.length - 1) === CHAR_FORWARD_SLASH;

    path = normalizeString(path, !isAbsolute, '/', isPosixPathSeparator);
    if (path.length === 0) {
      if (isAbsolute) return '/';
      return trailingSeparator ? './' : '.';
    }
    if (trailingSeparator) path += '/';
    return isAbsolute ? `/${path}` : path;
  },

  isAbsolute(path) {
    validateString(path, 'path');
    return path.length > 0 && codeAt(path, 0) === CHAR_FORWARD_SLASH;
  },

  join(...args) {
    if (args.length === 0) return '.';
    let joined;
    for (let i = 0; i < args.length; ++i) {
      const arg = args[i];
      validateString(arg, 'path');
      if (arg.length > 0) {
        if (joined === undefined) joined = arg;
        else joined += `/${arg}`;
      }
    }
    if (joined === undefined) return '.';
    return posix.normalize(joined);
  },

  relative(from, to) {
    validateString(from, 'from');
    validateString(to, 'to');
    if (from === to) return '';

    from = posix.resolve(from);
    to = posix.resolve(to);
    if (from === to) return '';

    const fromStart = 1;
    const fromEnd = from.length;
    const fromLen = fromEnd - fromStart;
    const toStart = 1;
    const toLen = to.length - toStart;

    const length = fromLen < toLen ? fromLen : toLen;
    let lastCommonSep = -1;
    let i = 0;
    for (; i < length; i++) {
      const fromCode = codeAt(from, fromStart + i);
      if (fromCode !== codeAt(to, toStart + i)) break;
      if (fromCode === CHAR_FORWARD_SLASH) lastCommonSep = i;
    }

    if (i === length) {
      if (toLen > length) {
        if (codeAt(to, toStart + i) === CHAR_FORWARD_SLASH) {
          return sliceStr(to, toStart + i + 1);
        }
        if (i === 0) {
          return sliceStr(to, toStart + i);
        }
      } else if (fromLen > length) {
        if (codeAt(from, fromStart + i) === CHAR_FORWARD_SLASH) {
          lastCommonSep = i;
        } else if (i === 0) {
          lastCommonSep = 0;
        }
      }
    }

    let out = '';
    for (i = fromStart + lastCommonSep + 1; i <= fromEnd; ++i) {
      if (i === fromEnd || codeAt(from, i) === CHAR_FORWARD_SLASH) {
        out += out.length === 0 ? '..' : '/..';
      }
    }
    return `${out}${sliceStr(to, toStart + lastCommonSep)}`;
  },

  toNamespacedPath(path) {
    return path;
  },

  dirname(path) {
    validateString(path, 'path');
    if (path.length === 0) return '.';
    const hasRoot = codeAt(path, 0) === CHAR_FORWARD_SLASH;
    let end = -1;
    let matchedSlash = true;
    for (let i = path.length - 1; i >= 1; --i) {
      if (codeAt(path, i) === CHAR_FORWARD_SLASH) {
        if (!matchedSlash) {
          end = i;
          break;
        }
      } else {
        matchedSlash = false;
      }
    }

    if (end === -1) return hasRoot ? '/' : '.';
    if (hasRoot && end === 1) return '//';
    return sliceStr(path, 0, end);
  },

  basename(path, suffix) {
    if (suffix !== undefined) validateString(suffix, 'suffix');
    validateString(path, 'path');

    let start = 0;
    let end = -1;
    let matchedSlash = true;

    if (suffix !== undefined && suffix.length > 0 && suffix.length <= path.length) {
      if (suffix === path) return '';
      let extIdx = suffix.length - 1;
      let firstNonSlashEnd = -1;
      for (let i = path.length - 1; i >= 0; --i) {
        const code = codeAt(path, i);
        if (code === CHAR_FORWARD_SLASH) {
          if (!matchedSlash) {
            start = i + 1;
            break;
          }
        } else {
          if (firstNonSlashEnd === -1) {
            matchedSlash = false;
            firstNonSlashEnd = i + 1;
          }
          if (extIdx >= 0) {
            if (code === codeAt(suffix, extIdx)) {
              if (--extIdx === -1) {
                end = i;
              }
            } else {
              extIdx = -1;
              end = firstNonSlashEnd;
            }
          }
        }
      }
      if (start === end) return '';
      if (end === -1) end = path.length;
      return sliceStr(path, start, end);
    }

    for (let i = path.length - 1; i >= 0; --i) {
      if (codeAt(path, i) === CHAR_FORWARD_SLASH) {
        if (!matchedSlash) {
          start = i + 1;
          break;
        }
      } else if (end === -1) {
        matchedSlash = false;
        end = i + 1;
      }
    }
    if (end === -1) return '';
    return sliceStr(path, start, end);
  },

  extname(path) {
    validateString(path, 'path');
    let startDot = -1;
    let startPart = 0;
    let end = -1;
    let matchedSlash = true;
    let preDotState = 0;

    for (let i = path.length - 1; i >= 0; --i) {
      const code = codeAt(path, i);
      if (code === CHAR_FORWARD_SLASH) {
        if (!matchedSlash) {
          startPart = i + 1;
          break;
        }
        continue;
      }
      if (end === -1) {
        matchedSlash = false;
        end = i + 1;
      }
      if (code === CHAR_DOT) {
        if (startDot === -1) startDot = i;
        else if (preDotState !== 1) preDotState = 1;
      } else if (startDot !== -1) {
        preDotState = -1;
      }
    }

    if (
      startDot === -1 ||
      end === -1 ||
      preDotState === 0 ||
      (preDotState === 1 && startDot === end - 1 && startDot === startPart + 1)
    ) {
      return '';
    }
    return sliceStr(path, startDot, end);
  },

  format(pathObject) {
    return _format('/', pathObject);
  },

  parse(path) {
    validateString(path, 'path');
    const ret = { root: '', dir: '', base: '', ext: '', name: '' };
    if (path.length === 0) return ret;
    const isAbsolute = codeAt(path, 0) === CHAR_FORWARD_SLASH;
    let start;
    if (isAbsolute) {
      ret.root = '/';
      start = 1;
    } else {
      start = 0;
    }
    let startDot = -1;
    let startPart = 0;
    let end = -1;
    let matchedSlash = true;
    let i = path.length - 1;
    let preDotState = 0;

    for (; i >= start; --i) {
      const code = codeAt(path, i);
      if (code === CHAR_FORWARD_SLASH) {
        if (!matchedSlash) {
          startPart = i + 1;
          break;
        }
        continue;
      }
      if (end === -1) {
        matchedSlash = false;
        end = i + 1;
      }
      if (code === CHAR_DOT) {
        if (startDot === -1) startDot = i;
        else if (preDotState !== 1) preDotState = 1;
      } else if (startDot !== -1) {
        preDotState = -1;
      }
    }

    if (end !== -1) {
      const start2 = startPart === 0 && isAbsolute ? 1 : startPart;
      if (
        startDot === -1 ||
        preDotState === 0 ||
        (preDotState === 1 && startDot === end - 1 && startDot === startPart + 1)
      ) {
        ret.base = ret.name = sliceStr(path, start2, end);
      } else {
        ret.name = sliceStr(path, start2, startDot);
        ret.base = sliceStr(path, start2, end);
        ret.ext = sliceStr(path, startDot, end);
      }
    }

    if (startPart > 0) ret.dir = sliceStr(path, 0, startPart - 1);
    else if (isAbsolute) ret.dir = '/';

    return ret;
  },

  sep: '/',
  delimiter: ':',
  win32: null,
  posix: null,
};

posix._makeLong = posix.toNamespacedPath;

posix.win32 = win32.win32 = win32;
posix.posix = win32.posix = posix;

module.exports = { posix, win32 };
