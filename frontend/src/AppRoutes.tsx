import React, { FC } from "react";
import { Navigate, Route, Routes, useParams } from "react-router-dom";

import App from "./App/App";
import InfoPage from "./InfoPage/InfoPage.";
import { isoFormat } from "./utils/eventTime";
import {
  appDayRoute,
  appRootRoute,
  infoParentRoute,
  isValidDateParam,
  makeAppRouteLink,
} from "./utils/routes";

const fallbackLink = makeAppRouteLink(isoFormat(new Date()));

const DayPage: FC = () => {
  const { date } = useParams();

  if (!isValidDateParam(date)) {
    return <Navigate to={fallbackLink} replace />;
  }

  return <App />;
};

const AppRoutes: FC = () => (
  <Routes>
    <Route
      path={appRootRoute}
      element={<Navigate to={fallbackLink} replace />}
    />
    <Route path={infoParentRoute} element={<InfoPage />} />
    <Route path={appDayRoute} element={<DayPage />} />
    <Route path="*" element={<Navigate to={fallbackLink} replace />} />
  </Routes>
);

export default AppRoutes;
