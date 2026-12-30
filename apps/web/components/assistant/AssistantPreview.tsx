import { ASK_COPY } from "@/lib/assistant/client/copy";

const questions = [
  ["What changed in the latest version of this bill?", "Compare the two versions and check the cited sections against the bill text."],
  ["Which legislators changed their votes?", "Compare the named Aye and Nay votes in two roll calls."],
  ["Which committees heard bills on housing?", "Follow the committee records back to each bill and hearing."],
  ["Which statutes would this bill amend?", "Open the referenced code sections alongside the proposed language."],
];

export function AssistantPreview({ signInHref }: { signInHref: string }) {
  return (
    <div className="ask-preview">
      <p className="lede">Ask about bills, roll calls, legislators, committees, statutes and dashboards. Follow citations back to the public record.</p>
      <h3>Example questions</h3>
      {questions.map(([question, detail]) => (
        <details key={question}>
          <summary>{question}</summary>
          <p>{detail}</p>
        </details>
      ))}
      <p>{ASK_COPY.signed_out} Bring your own API key on the AI models page or use Chrome’s built-in model on supported devices. Your provider may charge for requests.</p>
      <div className="preview-actions">
        <a className="btn primary" href={signInHref}>{ASK_COPY.signed_out_action}</a>
        <a className="btn" href={signInHref.replace(/^\/sign-in/, "/sign-up")}>Create an account</a>
      </div>
    </div>
  );
}
