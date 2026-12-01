import React, { FC } from "react";
import { createRoot } from "react-dom/client";
import {
  BrowserRouter as Router,
  Navigate,
  Route,
  Routes,
  useParams,
} from "react-router-dom";
import { RestfulProvider } from "restful-react";

import App from "./App/App";
import ScrollToTop from "./Helpers/ScrollToTop";
import { isoFormat } from "./utils/eventTime";
import {
  appRootRoute,
  appDayRoute,
  makeAppRouteLink,
  infoRootRoute,
  isValidDateParam,
} from "./utils/routes";
import InfoPage from "./InfoPage/InfoPage.";
import backendBasePath from "./utils/config";

const fallbackLink = makeAppRouteLink(isoFormat(new Date()));

const ApiProvider = RestfulProvider as React.ComponentType<{
  base: string;
  children?: React.ReactNode;
}>;

const DayPage: FC = () => {
  const { date } = useParams();

  if (!isValidDateParam(date)) {
    return <Navigate to={fallbackLink} replace />;
  }

  return <App />;
};

const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error("Root element not found");
}

createRoot(rootElement).render(
  <React.StrictMode>
    <ApiProvider base={backendBasePath}>
      <Router>
        <ScrollToTop />
        <Routes>
          <Route
            path={appRootRoute}
            element={<Navigate to={fallbackLink} replace />}
          />
          <Route path={infoRootRoute} element={<InfoPage />} />
          <Route path={appDayRoute} element={<DayPage />} />
          <Route path="*" element={<Navigate to={fallbackLink} replace />} />
        </Routes>
      </Router>
    </ApiProvider>
  </React.StrictMode>,
);
