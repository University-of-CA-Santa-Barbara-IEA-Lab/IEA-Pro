import type { CanvasSegment, CanvasView } from "./ui-types";

export type StoryMoveResult = {
  view?: CanvasView;
  active?: CanvasSegment;
  index?: number;
  total?: number;
  reachedEnd?: boolean;
  pauseAfter?: boolean;
  error?: string;
};

function normalized(value: string) {
  return value.trim().toLocaleLowerCase();
}

export function moveCanvasStory(view: CanvasView, target: string): StoryMoveResult {
  const story = view.story;
  if (!story?.segments.length) return { error: "No guided story is currently open." };

  const current = Math.max(0, story.segments.findIndex((segment) => segment.id === story.activeSegmentId));
  const requested = normalized(target);
  let index = -1;

  if (requested === "next") index = Math.min(story.segments.length - 1, current + 1);
  else if (requested === "previous" || requested === "back") index = Math.max(0, current - 1);
  else if (requested === "first" || requested === "top") index = 0;
  else if (requested === "last") index = story.segments.length - 1;
  else index = story.segments.findIndex((segment) =>
    normalized(segment.id) === requested || normalized(segment.title) === requested
  );

  if (index < 0) {
    return { error: `Story segment not found. Available segments: ${story.segments.map((segment) => `${segment.id} (${segment.title})`).join(", ")}` };
  }

  const active = story.segments[index];
  const visitedSegmentIds = story.visitedSegmentIds.includes(active.id)
    ? [...story.visitedSegmentIds]
    : [...story.visitedSegmentIds, active.id];
  return {
    view: {
      ...view,
      story: { ...story, activeSegmentId: active.id, visitedSegmentIds },
    },
    active,
    index,
    total: story.segments.length,
    reachedEnd: index === story.segments.length - 1,
    pauseAfter: Boolean(active.pauseAfter),
  };
}
