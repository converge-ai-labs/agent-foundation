import { createHash } from "node:crypto";
import { relative } from "node:path";
import { BaseSequencer, type TestSpecification } from "vitest/node";

type Weighted<T> = { value: T; key: string; milliseconds: number };

/** Longest-processing-time first: each discovered file goes in one shard. */
export function balanceShards<T>(files: Weighted<T>[], count: number): T[][] {
  const shards = Array.from({ length: count }, () => ({
    milliseconds: 0,
    files: [] as T[],
  }));
  const ordered = [...files].sort(
    (a, b) =>
      b.milliseconds - a.milliseconds ||
      (a.key < b.key ? -1 : a.key > b.key ? 1 : 0),
  );
  for (const file of ordered) {
    const shard = shards.reduce((lightest, candidate) =>
      candidate.milliseconds < lightest.milliseconds ? candidate : lightest,
    );
    shard.files.push(file.value);
    shard.milliseconds += file.milliseconds;
  }
  return shards.map(({ files }) => files);
}

/** Use checked-in estimates so independently started runners agree on membership. */
export function durationSequencer(
  durations: Record<string, number>,
  unweightedProject?: string,
) {
  return class DurationSequencer extends BaseSequencer {
    private weight(file: TestSpecification): Weighted<TestSpecification> {
      const path = relative(this.ctx.config.root, file.moduleId).replaceAll(
        "\\",
        "/",
      );
      return {
        value: file,
        key: `${file.project.name}:${path}`,
        // An unmeasured DOM test costs more to collect than a small Node test.
        milliseconds:
          durations[path] ??
          (/(?:\.dom\.test\.ts|\.tsx)$/.test(path) ? 1600 : 400),
      };
    }

    async sort(files: TestSpecification[]) {
      const { shuffle, seed } = this.ctx.config.sequence;
      if (shuffle) {
        return files
          .map((file) => ({
            file,
            order: createHash("sha256")
              .update(`${seed}:${this.weight(file).key}`)
              .digest("hex"),
          }))
          .sort(
            (a, b) =>
              a.file.project.config.sequence.groupOrder -
                b.file.project.config.sequence.groupOrder ||
              a.order.localeCompare(b.order),
          )
          .map(({ file }) => file);
      }
      const sorted = await super.sort(files);
      // History also starts expensive files early on a fresh sharded runner.
      return this.ctx.config.shard
        ? sorted.sort(
            (a, b) =>
              a.project.config.sequence.groupOrder -
                b.project.config.sequence.groupOrder ||
              this.weight(b).milliseconds - this.weight(a).milliseconds,
          )
        : sorted;
    }
    async shard(files: TestSpecification[]) {
      const { shard } = this.ctx.config;
      if (!shard) return files;
      // Keep protocol membership independent of unit estimates if someone shards
      // a local run of all projects instead of selecting --project=unit.
      const unweighted = files.filter(
        (file) => file.project.name === unweightedProject,
      );
      const weighted = files
        .filter((file) => file.project.name !== unweightedProject)
        .map((file) => this.weight(file));
      return [
        ...balanceShards(weighted, shard.count)[shard.index - 1],
        ...(unweighted.length ? await super.shard(unweighted) : []),
      ];
    }
  };
}
