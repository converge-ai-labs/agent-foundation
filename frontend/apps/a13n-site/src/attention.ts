import { $$ } from "./dom";

const copy = {
  en: {
    group: "Coordinator attention control loop",
    play: "Play",
    pause: "Pause",
    replay: "Replay",
    acts: [
      [
        "Dispatch",
        "Goal & repository guardrails",
        "Carbon anchors the goal and repository standards, dispatches a design worker, and ends its turn until automatic follow-up wakes it.",
      ],
      [
        "Design",
        "Multi-round contract convergence",
        "Carbon and Astra inspect specs and boundaries across rounds until a testable contract settles, keeping main untouched.",
      ],
      [
        "Execute",
        "Isolated worktree churn",
        "Sol edits and verifies inside .worktrees/envd-screen-stream. Build logs and retries accumulate only in Sol’s history.",
      ],
      [
        "Converge",
        "Fresh audit, auto-rework & PR check",
        "A fresh Astra Thread audits the full candidate, including ?? files. Carbon routes fixes back to Sol and verifies the published PR and CI.",
      ],
    ],
  },
  "zh-CN": {
    group: "Coordinator 注意力调度与收敛循环",
    play: "播放",
    pause: "暂停",
    replay: "重播",
    acts: [
      [
        "调度",
        "锚定目标与仓库基线",
        "Carbon 锚定目标与仓库规范，派发设计任务后结束本轮，等待自动跟进机制唤醒。",
      ],
      [
        "设计",
        "多轮推敲，收敛契约",
        "Carbon 与 Astra 围绕 spec 与模块边界多轮推敲，在不动主分支的前提下收敛出可测试的契约。",
      ],
      [
        "执行",
        "隔离工作树消化实现噪音",
        "Sol 在独立工作树中完成跨层编码与验证，编译报错和重试只留在 Sol 的上下文里。",
      ],
      [
        "收敛",
        "独立审查、自动打回与发布核验",
        "全新的 Astra Thread 审查完整变更（含 ?? 新文件）。Carbon 自动将问题打回同一工作树，并核验最终的 PR 与 CI。",
      ],
    ],
  },
};

const duration = 4200;

export function mountAttentionStages() {
  for (const svg of $$<SVGSVGElement>(".attention-stage")) {
    const labels =
      copy[document.documentElement.lang === "zh-CN" ? "zh-CN" : "en"];
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const cues = $$<SVGElement>("[data-cues]", svg);
    const box = document.createElement("div");
    box.className = "attention-inspector";
    const controls = document.createElement("div");
    controls.setAttribute("role", "group");
    controls.setAttribute("aria-label", labels.group);
    const toggle = document.createElement("button");
    toggle.type = "button";
    const description = document.createElement("div");
    const title = document.createElement("strong");
    const note = document.createElement("div");
    description.append(title, note);
    const steps = labels.acts.map(([name], i) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = name;
      button.onclick = () => {
        playing = false;
        index = i;
        elapsed = (i + 1) * duration;
        sync();
      };
      return button;
    });
    controls.append(toggle, ...steps);
    box.append(controls, description);
    svg.closest(".fig-scroll")!.after(box);

    const end = duration * steps.length;
    let visible = false;
    let playing = !reduced.matches;
    let elapsed = playing ? 0 : duration;
    let index = 0;
    let previous = 0;
    let frame = 0;

    function render() {
      // A manually selected act rests at its end; Play continues with the next one.
      if (playing) index = Math.floor(elapsed / duration);
      const progress = elapsed / duration - index;
      const act = String(index + 1);
      const beat = String(Math.min(2, Math.floor(progress * 3)));
      steps[index].style.setProperty("--progress", String(progress));
      if (svg.dataset.act === act && svg.dataset.beat === beat) return;
      if (svg.dataset.act !== act) {
        steps.forEach((step, i) =>
          step.setAttribute("aria-pressed", String(index === i)),
        );
        const [, heading, text] = labels.acts[index];
        title.textContent = heading;
        note.textContent = text;
      }
      svg.dataset.act = act;
      svg.dataset.beat = beat;
      // Each cue names an entire act (3) or a single act/beat pair (31).
      for (const element of cues) {
        const keys = element.dataset.cues!.split(" ");
        element.classList.toggle(
          "lit",
          keys.includes(act) || keys.includes(act + beat),
        );
      }
    }

    function tick(now: number) {
      elapsed = Math.min(end, elapsed + Math.max(0, now - previous));
      previous = now;
      if (elapsed === end) {
        index = steps.length - 1;
        playing = false;
        sync();
        return;
      }
      render();
      frame = requestAnimationFrame(tick);
    }

    function sync() {
      cancelAnimationFrame(frame);
      toggle.hidden = reduced.matches;
      toggle.textContent = playing
        ? labels.pause
        : elapsed === end
          ? labels.replay
          : labels.play;
      description.setAttribute("aria-live", playing ? "off" : "polite");
      render();
      if (playing && visible && !document.hidden) {
        previous = performance.now();
        frame = requestAnimationFrame(tick);
      }
    }

    toggle.onclick = () => {
      if (elapsed === end) elapsed = 0;
      playing = !playing;
      sync();
    };
    reduced.addEventListener("change", () => {
      if (reduced.matches) {
        playing = false;
        elapsed = (index + 1) * duration;
      }
      sync();
    });
    document.addEventListener("visibilitychange", sync);
    new IntersectionObserver(
      ([entry]) => {
        visible = entry.intersectionRatio >= 0.3;
        sync();
      },
      { threshold: 0.3 },
    ).observe(box.closest("figure")!);
    sync();
    requestAnimationFrame(() => svg.classList.add("ready"));
  }
}
