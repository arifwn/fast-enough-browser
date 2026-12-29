'use strict';
// Each case is run in turn; its result, or the error it threw, is printed as
// one JSON object at the end.
const cases = [];
const test = (name, body) => cases.push([name, body]);
const describe = (error) => [
  error.constructor.name, error.code ?? null, error.errno ?? null, error.message,
];
const attempt = async (body) => {
  try {
    return await body();
  } catch (error) {
    return { threw: describe(error) };
  }
};
setImmediate(async () => {
  const results = {};
  for (const [name, body] of cases) results[name] = await attempt(body);
  console.log(JSON.stringify(results, null, 1));
});
