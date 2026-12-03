import React, { FC } from "react";
import { Route, Routes } from "react-router-dom";

import { infoIndexChildRoute, apiInfoChildRoute } from "../utils/routes";
import LandingPage from "./LandingPage";
import ApiInfoPage from "./ApiInfoPage";

const InfoPage: FC = () => (
  <Routes>
    <Route path={apiInfoChildRoute} element={<ApiInfoPage />} />
    <Route path={infoIndexChildRoute} element={<LandingPage />} />
  </Routes>
);

export default InfoPage;
