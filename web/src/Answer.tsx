import { useRef, useState, type ReactNode } from "react";
import Markdown from "react-markdown";
import highlight from "rehype-highlight";
import { Copy, Check } from "lucide-react";
import "highlight.js/styles/github-dark.css";
import "./answer.css";

function CodeBlock({ children }: { children?: ReactNode }) {
  const block = useRef<HTMLPreElement>(null);
  const [message, setMessage] = useState("Copy");
  async function copy() {
    try {
      await navigator.clipboard.writeText(
        (block.current?.textContent || "").replace(/\n$/, ""),
      );
      setMessage("Copied");
    } catch {
      setMessage("Select code to copy");
    }
    window.setTimeout(() => setMessage("Copy"), 2200);
  }
  return (
    <div className="code-block">
      <div className="code-toolbar">
        <span>Code</span>
        <button type="button" onClick={copy} aria-live="polite">
          {message === "Copied" ? <Check size={15} /> : <Copy size={15} />}{" "}
          {message}
        </button>
      </div>
      <pre ref={block}>{children}</pre>
    </div>
  );
}

export default function Answer({ text }: { text: string }) {
  return (
    <div className="answer-body">
      <Markdown
        skipHtml
        unwrapDisallowed
        allowedElements={[
          "p",
          "br",
          "pre",
          "code",
          "span",
          "strong",
          "em",
          "ul",
          "ol",
          "li",
          "blockquote",
          "h2",
          "h3",
          "h4",
          "hr",
        ]}
        rehypePlugins={[
          [
            highlight,
            {
              detect: true,
              subset: [
                "bash",
                "python",
                "json",
                "sql",
                "yaml",
                "javascript",
                "cpp",
              ],
            },
          ],
        ]}
        components={{ pre: CodeBlock }}
      >
        {text}
      </Markdown>
    </div>
  );
}
