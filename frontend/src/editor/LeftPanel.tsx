// The editor's left column: Grow (when to post, hooks and titles, competitors) and Media (the project's files).
import { useState } from "react"
import type { TrimTarget } from "../trim/TrimBench"
import { GrowPanel } from "./grow/GrowPanel"
import { MediaPanel } from "./MediaPanel"

type LeftTab = "grow" | "media"
const KEY = "studio.leftTab"

export function LeftPanel({ onTrim }: { onTrim: (t: TrimTarget) => void }) {
  const [tab, setTab] = useState<LeftTab>(() => (localStorage.getItem(KEY) as LeftTab) || "grow")
  const pick = (t: LeftTab) => { setTab(t); localStorage.setItem(KEY, t) }
  return (
    <aside className="panel left left-tabs" data-testid="left-panel">
      <nav className="left-tabbar" role="tablist" aria-label="Left panel">
        <button role="tab" aria-selected={tab === "grow"} className={tab === "grow" ? "on" : ""}
          data-testid="left-tab-grow" onClick={() => pick("grow")}>Grow</button>
        <button role="tab" aria-selected={tab === "media"} className={tab === "media" ? "on" : ""}
          data-testid="left-tab-media" onClick={() => pick("media")}>Media</button>
      </nav>
      <div className="left-body">
        {tab === "grow" ? <GrowPanel /> : <MediaPanel onTrim={onTrim} />}
      </div>
    </aside>
  )
}
