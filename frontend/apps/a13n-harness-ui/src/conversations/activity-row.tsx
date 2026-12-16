import type { ReactNode } from "react";
import { DotsThree } from "@phosphor-icons/react";
import { Button, Menu, MenuPopup, MenuTrigger } from "a13n-ui";
import styles from "./background.module.css";

type ActivityRowProps = {
  icon: ReactNode;
  title: ReactNode;
  tooltip?: string;
  description?: ReactNode;
  metadata?: ReactNode;
  action?: ReactNode;
} & ({ onOpen: () => void } | { href: string } | { menu: ReactNode });

export function ActivityRow(props: ActivityRowProps) {
  const { icon, title, tooltip, description, metadata, action } = props;
  const content = (
    <>
      <span className={styles.icon}>{icon}</span>
      <span className={styles.name} title={tooltip}>
        {title}
      </span>
      {description && <span className={styles.detail}>{description}</span>}
      {metadata && <span className={styles.metadata}>{metadata}</span>}
    </>
  );
  return (
    <li className={styles.row}>
      {"onOpen" in props ? (
        <button type="button" className={styles.item} onClick={props.onOpen}>
          {content}
        </button>
      ) : "href" in props ? (
        <a
          className={styles.item}
          href={props.href}
          target="_blank"
          rel="noopener noreferrer"
        >
          {content}
        </a>
      ) : props.menu ? (
        <Menu modal={false}>
          <MenuTrigger
            className={styles.item}
            openOnHover
            delay={180}
            closeDelay={150}
          >
            {content}
            <Button
              render={<span />}
              variant="ghost"
              size="icon-sm"
              className={styles.menuAction}
            >
              <DotsThree aria-hidden />
            </Button>
          </MenuTrigger>
          <MenuPopup side="left" align="start">
            {props.menu}
          </MenuPopup>
        </Menu>
      ) : (
        <div className={styles.item}>{content}</div>
      )}
      {metadata && action ? (
        <span className={styles.action}>{action}</span>
      ) : (
        action
      )}
    </li>
  );
}
