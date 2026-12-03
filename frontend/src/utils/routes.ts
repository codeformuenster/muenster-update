// Routes should end with a slash (/)!
import * as pathToRegexp from "path-to-regexp";

export const appRootRoute = "/";

const datePattern = /^\d{4}-\d{2}-\d{2}$/;
const datePathParameter = ":date";

export const appDayRoute = `${appRootRoute}${datePathParameter}/`;

const dateToPath = pathToRegexp.compile(appDayRoute);

export const isValidDateParam: (date?: string) => boolean = (date) =>
  !!date && datePattern.test(date);

export const makeAppRouteLink: (date?: string) => string = (date) => {
  if (!date) {
    return appRootRoute;
  }

  return dateToPath({ date });
};

export const infoRootRoute = "/info/";
export const infoParentRoute = `${infoRootRoute}/*`;
export const infoIndexChildRoute = "/";

export const apiInfoRoute = `${infoRootRoute}api/`;
export const apiInfoChildRoute = "api/";
