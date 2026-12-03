import React from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter as Router } from "react-router-dom";
import { RestfulProvider } from "restful-react";

import AppRoutes from "./AppRoutes";
import ScrollToTop from "./Helpers/ScrollToTop";
import backendBasePath from "./utils/config";

const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error("Root element not found");
}

const ApiProvider = RestfulProvider as React.ComponentType<{
  base: string;
  children?: React.ReactNode;
}>;

createRoot(rootElement).render(
  <React.StrictMode>
    <ApiProvider base={backendBasePath}>
      <Router>
        <ScrollToTop />
        <AppRoutes />
      </Router>
    </ApiProvider>
  </React.StrictMode>,
);
