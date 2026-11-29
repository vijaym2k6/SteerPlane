import { DEMO_MODE } from "@/services/demo-data";

const DOCS_QUICKSTART = "https://docs.steerplane.com/docs/quickstart";
const GITHUB_URL = "https://github.com/vijaym2k6/SteerPlane";

/**
 * Top bar shown only on the hosted demo (NEXT_PUBLIC_STEERPLANE_DEMO=true).
 * Says the data is sample and read-only, and points to running the real
 * thing. Renders nothing for self-hosted installs.
 */
export default function DemoBanner() {
    if (!DEMO_MODE) return null;

    return (
        <div className="dk-demo-bar">
            <span>
                <strong>Live demo</strong> with sample data, read-only. To watch your own agents, run SteerPlane yourself.
            </span>
            <a href={DOCS_QUICKSTART} target="_blank" rel="noopener noreferrer" className="dk-demo-bar-link">
                Quickstart
            </a>
            <a href={GITHUB_URL} target="_blank" rel="noopener noreferrer" className="dk-demo-bar-quiet">
                GitHub
            </a>
        </div>
    );
}
