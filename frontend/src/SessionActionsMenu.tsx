import { Link } from "react-router-dom";

import type { AuthUser, GradingSession } from "./api";
import { Button } from "./Button";
import type { SessionAction } from "./sessionDetail";
import type { useActionsMenu } from "./useActionsMenu";
import { cx } from "./cx";

interface SessionActionsMenuProps {
  session: GradingSession;
  user: AuthUser | null;
  menu: ReturnType<typeof useActionsMenu>;
  onAction: (action: SessionAction) => void;
  onEditDetails: () => void;
  /** Download the summary; the menu stays open, saying so, until the file is made. */
  onDownloadSummary: () => void;
  preparingSummary: boolean;
}

function MenuItem({
  danger,
  disabled,
  onClick,
  children,
}: {
  danger?: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: string;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      className={cx("gsd-dropdown-item", danger && "gsd-danger-text")}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

/** What this viewer may still do to the session, as a menu under one button. */
export function SessionActionsMenu({
  session,
  user,
  menu,
  onAction,
  onEditDetails,
  onDownloadSummary,
  preparingSummary,
}: SessionActionsMenuProps) {
  const { open, setOpen, menuRef, buttonRef, panelRef, onMenuKeyDown } = menu;

  return (
    <div className="gsd-dropdown-wrap" ref={menuRef} data-clip-ok>
      <Button
        ref={buttonRef}
        variant="ghost"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-haspopup="menu"
        data-testid="gsd-actions-btn"
      >
        Session actions{" "}
        <span className="gsd-chevron-down" aria-hidden="true">
          ⌵
        </span>
      </Button>

      {open && (
        <div className="gsd-dropdown-menu menu-panel" ref={panelRef} role="menu" onKeyDown={onMenuKeyDown}>
          {/* The server decides, for this user, what may be done now. */}
          {session.can_edit_details && <MenuItem onClick={onEditDetails}>Edit details</MenuItem>}
          {session.can_open && <MenuItem onClick={() => onAction("OPEN")}>Open session</MenuItem>}
          {session.can_lock && <MenuItem onClick={() => onAction("LOCK")}>Lock session</MenuItem>}
          {session.can_complete && <MenuItem onClick={() => onAction("COMPLETE")}>Complete session</MenuItem>}
          {session.can_cancel && (
            <MenuItem danger onClick={() => onAction("CANCEL")}>
              Cancel session
            </MenuItem>
          )}
          {user?.can_read_audit_log && (
            <Link
              to={`/audit?subject=session:${session.id}`}
              role="menuitem"
              className="gsd-dropdown-item"
              onClick={() => setOpen(false)}
            >
              View history
            </Link>
          )}
          {session.can_download_summary && (
            <MenuItem disabled={preparingSummary} onClick={onDownloadSummary}>
              {preparingSummary ? "Preparing PDF…" : "Download summary (PDF)"}
            </MenuItem>
          )}
          {session.can_be_archived && <MenuItem onClick={() => onAction("ARCHIVE")}>Archive session</MenuItem>}
          {session.can_be_restored && <MenuItem onClick={() => onAction("RESTORE")}>Restore from archive</MenuItem>}
          {session.can_be_deleted && (
            <MenuItem danger onClick={() => onAction("DELETE")}>
              Delete session
            </MenuItem>
          )}
        </div>
      )}
    </div>
  );
}
