import { createRoot } from "react-dom/client";
import { Welcome } from "./Welcome";

// The public tour can run on its own, without probing a server or opening a run.
createRoot(document.getElementById("root")!).render(<Welcome />);
