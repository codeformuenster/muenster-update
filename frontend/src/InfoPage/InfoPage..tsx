import React, { FC } from "react";
import { Route, Routes } from "react-router-dom";

import { infoRootRoute, apiInfoRoute } from "../utils/routes";
import LandingPage from "./LandingPage";
import ApiInfoPage from "./ApiInfoPage";

const InfoPage: FC = () => (
  <Routes>
    <Route path={apiInfoRoute} element={<ApiInfoPage />} />
    <Route path={infoRootRoute} element={<LandingPage />} />
  </Routes>
);

export default InfoPage;
