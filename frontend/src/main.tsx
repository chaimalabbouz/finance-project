import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createApi } from "./api";
import { App } from "./App";
import { AppProvider } from "./state/app";
import "./styles/base.css";
import "./styles/chat.css";
import "./styles/evidence.css";
import "./styles/pages.css";
import "./styles/home.css";

const root = createRoot(document.getElementById("root")!);
const api = await createApi();
root.render(
  <StrictMode>
    <AppProvider api={api}>
      <App />
    </AppProvider>
  </StrictMode>,
);
