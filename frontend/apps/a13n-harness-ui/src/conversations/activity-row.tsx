import type { ReactNode } from "react";
import { ArrowSquareOut, DotsThree } from "@phosphor-icons/react";
import { Menu, MenuPopup, MenuTrigger } from "a13n-ui";
import styles from "./background.module.css";

type ActivityRowProps = {
  icon: ReactNode;
  title: ReactNode;
  tooltip?: string;
  description?: ReactNode;
  metadata?: ReactNode;
  action?: ReactNode;
} & (
  | { onOpen: () => void }
  | { href: string }
  | { menu: ReactNode; open: boolean; onOpenChange: (open: boolean) => void }
);

export function ActivityRow(props: ActivityRowProps) {
  const { icon, title, tooltip, description, metadata, action } = props;
  const name = (
    <span className={styles.name} title={tooltip}>
      {title}
    </span>
  );
  const content = (
    <>
      <span className={styles.icon}>{icon}</span>
      {"href" in props ? (
        <span className={styles.externalTitle}>
          {name}
          <ArrowSquareOut size={13} aria-hidden="true" />
        </span>
      ) : (
        name
      )}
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
        <Menu modal={false} open={props.open} onOpenChange={props.onOpenChange}>
          <MenuTrigger className={styles.item}>
            {content}
            <span className={styles.menuAction} aria-hidden="true">
              <DotsThree size={16} />
            </span>
          </MenuTrigger>
          <MenuPopup align="end">{props.menu}</MenuPopup>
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
