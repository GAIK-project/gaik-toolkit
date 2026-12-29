import { describe, expect, test } from "bun:test";
import {
  flows,
  linkById,
  links,
  PART_HEIGHT,
  PART_WIDTH,
  partById,
  parts,
  zones,
} from "./architecture";

type Point = [number, number];

const onEdge = (partId: string, [x, y]: Point): boolean => {
  const part = partById.get(partId)!;
  const inX = x >= part.x && x <= part.x + PART_WIDTH;
  const inY = y >= part.y && y <= part.y + PART_HEIGHT;
  const edgeX = x === part.x || x === part.x + PART_WIDTH;
  const edgeY = y === part.y || y === part.y + PART_HEIGHT;
  return inX && inY && (edgeX || edgeY);
};

describe("the architecture diagram", () => {
  test("has each id once", () => {
    expect(partById.size).toBe(parts.length);
    expect(linkById.size).toBe(links.length);
  });

  test("keeps each part inside its zone", () => {
    for (const part of parts) {
      const zone = zones.find((item) => item.id === part.zone)!;
      expect(part.x).toBeGreaterThan(zone.x);
      expect(part.y).toBeGreaterThan(zone.y);
      expect(part.x + PART_WIDTH).toBeLessThan(zone.x + zone.width);
      expect(part.y + PART_HEIGHT).toBeLessThan(zone.y + zone.height);
    }
  });

  test("draws each arrow from the edge of one part to the edge of another", () => {
    for (const link of links) {
      expect([link.id, onEdge(link.from, link.points[0])]).toEqual([
        link.id,
        true,
      ]);
      expect([link.id, onEdge(link.to, link.points.at(-1)!)]).toEqual([
        link.id,
        true,
      ]);
    }
  });

  test("steps only along arrows that are drawn, and leaves none out", () => {
    const used = new Set(
      flows.flatMap((flow) => flow.steps.map((step) => step.link)),
    );
    for (const id of used) expect(linkById.has(id)).toBe(true);
    expect(used.size).toBe(links.length);
  });
});
