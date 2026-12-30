// The topic box on the dashboards index and a legislature's dashboard (K-951).
import { COPY } from "@/lib/topics/copy";
import { TopicForm } from "./TopicForm";
import "./topics.css";

export function TopicBox({ state }: { state?: string }) {
  return (
    <section className="section panel topic-box">
      <div className="section-head k-head">
        <h2>{COPY.dash_title}</h2>
      </div>
      <p className="topic-lede">{COPY.dash_lede}</p>
      <TopicForm hiddenState={state} />
    </section>
  );
}
