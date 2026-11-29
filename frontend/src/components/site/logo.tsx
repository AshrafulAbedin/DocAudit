import Link from "next/link";

import { cn } from "@/lib/utils";

// The mark: a page built from rounded tiles, its top-left corner folded, one tile lit in
// highlighter green (the evidence). 3 columns x 4 rows; [col, row, tone].
type Tone = "ink" | "soft" | "fold";
const TILES: [number, number, Tone][] = [
  [0, 0, "fold"],
  [1, 0, "ink"],
  [2, 0, "soft"],
  [0, 1, "ink"],
  [1, 1, "ink"],
  [2, 1, "soft"],
  [0, 2, "ink"],
  [1, 2, "soft"],
  [2, 2, "ink"],
  [0, 3, "ink"],
  [1, 3, "ink"],
  [2, 3, "soft"],
];
const CELL = 7;
const GAP = 1.5;
const at = (n: number) => n * (CELL + GAP);

/**
 * DocAudit wordmark. On hover the tiles pop in a diagonal wave and the green tile scans
 * down the page and back (CSS in globals.css, `.logo-*`); it also squashes on press
 * (`data-press`). Still with reduced motion.
 */
export function Logo({ className, href = "/" }: { className?: string; href?: string }) {
  return (
    <Link
      href={href}
      aria-label="DocAudit home"
      data-press=""
      className={cn("logo group/logo inline-flex items-center gap-3 rounded-full", className)}
    >
      <svg
        viewBox={`0 0 ${at(3) - GAP} ${at(4) - GAP}`}
        className="h-[2.35rem] w-auto shrink-0 overflow-visible"
        aria-hidden
      >
        {TILES.map(([col, row, tone]) => {
          const style = { "--d": `${(col + row) * 45}ms` } as React.CSSProperties;
          if (tone === "fold") {
            // the folded corner: a tile cut along its diagonal
            const x = at(col);
            const y = at(row);
            // inset by half the stroke, so the rounded joins land on the tile's edge
            return (
              <polygon
                key="fold"
                className="logo-tile logo-fold"
                style={style}
                points={`${x + CELL - 0.7},${y + 0.7} ${x + CELL - 0.7},${y + CELL - 0.7} ${x + 0.7},${y + CELL - 0.7}`}
              />
            );
          }
          return (
            <rect
              key={`${col}-${row}`}
              className={cn("logo-tile", tone === "soft" ? "logo-soft" : "logo-ink")}
              style={style}
              x={at(col)}
              y={at(row)}
              width={CELL}
              height={CELL}
              rx={1.8}
            />
          );
        })}
        {/* the evidence tile: sits on row 1, scans the page on hover */}
        <rect className="logo-mark" x={at(1)} y={at(1)} width={CELL} height={CELL} rx={1.8} />
      </svg>
      {/* "Audit" carries the same highlighter as the evidence tile */}
      <span className="text-[1.6rem] leading-none font-bold tracking-[-0.045em]">
        Doc<span className="logo-word-mark">Audit</span>
      </span>
    </Link>
  );
}
