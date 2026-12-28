// The js.node milestone (ADR 0042): marked, an ES module package, through
// import.
import { marked } from 'marked';

const markdown = `# Title

Some *emphasis*, **strong** text, \`code\` and a [link](https://example.com "t").

- one
- two
  1. nested
  2. list

> a quote
> over lines

\`\`\`js
const x = 1 < 2;
\`\`\`

| a | b |
|---|:-:|
| 1 | 2 |

Line one  
line two <span>html</span> & entities &copy;
`;
console.log(marked.parse(markdown));
console.log(marked.parseInline('**inline** _only_'));
console.log(JSON.stringify(marked.lexer('# h\n\npara').map((token) => token.type)));
