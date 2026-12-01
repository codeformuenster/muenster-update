import React, { FC } from "react";
import clsx from "clsx";
import styles from "./StyledProjectName.module.scss";

interface IStyledProjectNameProps {
  noBackground?: boolean;
}

const StyledProjectName: FC<IStyledProjectNameProps> = ({
  noBackground = false,
}) => (
  <span
    className={clsx(styles.styledName, {
      [styles.styledNameBackground]: !noBackground,
    })}
  >
    Münster Update
  </span>
);

export default StyledProjectName;
