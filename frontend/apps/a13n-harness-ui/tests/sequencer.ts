import { relative } from "node:path";
import { BaseSequencer, type TestSpecification } from "vitest/node";
import durations from "./test-durations.json" with { type: "json" };

// Rounded JUnit timings from complete WebUI runs 46652820708 and 46671373647.
const knownDurations: Record<string, number> = durations;

function filePath(spec: TestSpecification) {
  return relative(spec.project.config.root, spec.moduleId).replaceAll(
    "\\",
    "/",
  );
}

function weight(spec: TestSpecification) {
  const path = filePath(spec);
  // JUnit durations count test work. Budget separately for imports and jsdom.
  return (knownDurations[path] ?? 0.5) + (path.endsWith(".tsx") ? 1.5 : 0.5);
}

function longestFirst(files: TestSpecification[]) {
  return [...files].sort(
    (a, b) => weight(b) - weight(a) || filePath(a).localeCompare(filePath(b)),
  );
}

export default class DurationSequencer extends BaseSequencer {
  override async shard(files: TestSpecification[]) {
    const { index, count } = this.ctx.config.shard!;
    const shards = Array.from({ length: count }, () => ({
      files: [] as TestSpecification[],
      duration: 0,
    }));
    for (const spec of longestFirst(files)) {
      const shard = shards.reduce((first, next) =>
        next.duration < first.duration ? next : first,
      );
      shard.files.push(spec);
      shard.duration += weight(spec);
    }
    return shards[index - 1].files;
  }

  override async sort(files: TestSpecification[]) {
    if (
      this.ctx.config.shard ||
      files.every((spec) => spec.project.name === "protocol")
    )
      return longestFirst(files);
    return super.sort(files);
  }
}
