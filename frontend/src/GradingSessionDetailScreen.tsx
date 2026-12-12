import React, { useEffect, useMemo, useRef, useState } from "react";
import { keys } from "./queryKeys";
import { useDebouncedValue } from "./useDebouncedValue";
import { Link, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type CandidateProgress,
  GradingSession,
  archiveGradingSession,
  deleteGradingSession,
  downloadSessionSummary,
  restoreGradingSession,
  errorMessage,
  getAllGradingCandidates,
  getGradingSession,
  updateGradingSession,
} from "./api";
import { PageHeader } from "./PageHeader";
import { RecordPage } from "./RecordPage";
import { recordStatus, useIdParam } from "./recordStatus";
import { Alert } from "./Alert";
import { ArrowRightIcon, WarningIcon } from "./Icons";
import { useAuth } from "./auth";
import { CandidateDialogs } from "./CandidateDialogs";
import { SessionActionsMenu } from "./SessionActionsMenu";
import { SessionCandidatesSection } from "./SessionCandidatesSection";
import { SessionConfirmDialog, type SessionConfirm } from "./SessionConfirmDialog";
import { SessionEditDialog } from "./SessionEditDialog";
import { useServerForm } from "./forms";
import { SessionStatusBadge } from "./StatusBadge";
import "./GradingSessions.css";
import { buttonClass } from "./buttonClass";
import { SessionFacts, SessionLifecycle, SessionNotes } from "./SessionParts";
import {
  type SessionAction,
  confirmDetails,
  enrichCandidates,
  nextActionFor,
  toAttendanceCandidate,
} from "./sessionDetail";
import { useActionsMenu } from "./useActionsMenu";
import { useCandidateWork } from "./useCandidateWork";
import { usePdfDownload } from "./pdfDownloads";
import { PdfDownloadNotice } from "./PdfDownloadNotice";
import { counted } from "./plural";

export function GradingSessionDetailScreen(): React.ReactElement {
  const id = useIdParam();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  // The queries wait for a real id; 0 is never sent.
  const sessionId = id ?? 0;
  const valid = id !== null;
  const { user: currentUser } = useAuth();

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("ALL");

  const menu = useActionsMenu();
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<SessionConfirm | null>(null);
  const [cancellationReason, setCancellationReason] = useState("");

  const sessionQuery = useQuery({
    queryKey: keys.gradingSessions.detail(sessionId),
    queryFn: () => getGradingSession(sessionId),
    enabled: valid,
  });
  const candidatesQuery = useQuery({
    queryKey: keys.gradingCandidates.session(sessionId),
    queryFn: () => getAllGradingCandidates({ session: sessionId }),
    enabled: valid,
  });

  const session = sessionQuery.data;

  // A finished session may leave this viewer nothing to do: then there is no
  // menu. What it offers is the server's to say (SessionActionsMenu).
  const hasSessionActions = Boolean(
    session &&
    (session.can_edit_details ||
      session.can_open ||
      session.can_lock ||
      session.can_complete ||
      session.can_cancel ||
      currentUser?.can_read_audit_log ||
      session.can_be_deleted ||
      session.can_be_archived ||
      session.can_be_restored ||
      session.can_download_summary),
  );
  // Finishing a session can take the menu's button away with focus still on it.
  const headingRef = useRef<HTMLHeadingElement>(null);
  const hadSessionActions = useRef(false);
  useEffect(() => {
    if (hadSessionActions.current && !hasSessionActions && document.activeElement === document.body) {
      headingRef.current?.focus();
    }
    hadSessionActions.current = hasSessionActions;
  }, [hasSessionActions]);
  const cancelReasonRequired = Boolean(session?.cancel_reason_required);

  // A refused change may mean the grading moved on meanwhile: what the page offers is read again.
  const refreshSession = () => {
    void queryClient.invalidateQueries({ queryKey: keys.gradingSessions.detail(sessionId) });
    void queryClient.invalidateQueries({ queryKey: keys.gradingCandidates.session(sessionId) });
  };

  const showUpdated = (updated: GradingSession) => {
    // The response is the new state of this session; every list that
    // summarises it (the current and upcoming sessions, the years, the
    // pages, the move targets) needs refetching, but not this session.
    queryClient.setQueryData(keys.gradingSessions.detail(sessionId), updated);
    void queryClient.invalidateQueries({
      queryKey: keys.gradingSessions.all(),
      predicate: (query) => query.queryKey[1] !== "detail",
    });
    // What each candidate's row offers next depends on the session's status
    // (locking opens proposing), and the server names it, so the roster is
    // read again.
    void queryClient.invalidateQueries({ queryKey: keys.gradingCandidates.session(sessionId) });
  };

  const updateSessionMutation = useMutation({
    mutationFn: (payload: Parameters<typeof updateGradingSession>[1]) => updateGradingSession(sessionId, payload),
    onSuccess: (updated: GradingSession) => {
      showUpdated(updated);
      setConfirm(null);
      setCancellationReason("");
      setActionError(null);
    },
    onError: (err: unknown) => {
      setActionError(errorMessage(err, "The grading session could not be updated."));
      refreshSession();
    },
  });

  // The title, date and location, in their own dialog with its own errors.
  const [editingDetails, setEditingDetails] = useState(false);
  const detailsForm = useServerForm(["title", "grading_date", "location"]);
  const detailsMutation = useMutation({
    mutationFn: (payload: Parameters<typeof updateGradingSession>[1]) => updateGradingSession(sessionId, payload),
    onSuccess: (updated: GradingSession) => {
      showUpdated(updated);
      setEditingDetails(false);
    },
    onError: (err) => {
      detailsForm.handle(err, "The grading's details could not be saved.");
      refreshSession();
    },
  });

  // Archiving or restoring changes what the lists show, never the session.
  const archiveMutation = useMutation({
    mutationFn: (action: "ARCHIVE" | "RESTORE") =>
      action === "ARCHIVE" ? archiveGradingSession(sessionId) : restoreGradingSession(sessionId),
    onSuccess: (updated: GradingSession) => {
      queryClient.setQueryData(keys.gradingSessions.detail(sessionId), updated);
      void queryClient.invalidateQueries({
        queryKey: keys.gradingSessions.all(),
        predicate: (query) => query.queryKey[1] !== "detail",
      });
      setConfirm(null);
      setActionError(null);
    },
    onError: (err: unknown) =>
      setActionError(errorMessage(err, "The grading session could not be archived or restored.")),
  });

  const deleteSessionMutation = useMutation({
    mutationFn: () => deleteGradingSession(sessionId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.gradingSessions.all() });
      void navigate("/gradings");
    },
    onError: (err: unknown) => setActionError(errorMessage(err, "The grading session could not be deleted.")),
  });
  const confirmPending =
    updateSessionMutation.isPending || deleteSessionMutation.isPending || archiveMutation.isPending;

  const work = useCandidateWork(sessionId, { setError: setActionError, setMessage: setActionMessage });
  // One PDF at a time from this page: the chosen candidates' or the summary.
  const download = usePdfDownload();

  const enrichedCandidates = useMemo(
    () => enrichCandidates(candidatesQuery.data?.results ?? []),
    [candidatesQuery.data],
  );
  // Searched and filtered by the server, like every list: the roster is read
  // whole (its counts and actions need every row), and the server says which
  // of them fit the words and where they stand.
  const searchTerm = useDebouncedValue(search.trim());
  const progress = statusFilter === "ALL" ? undefined : (statusFilter as CandidateProgress);
  const narrowed = searchTerm !== "" || progress !== undefined;
  const searchQuery = useQuery({
    queryKey: keys.gradingCandidates.search(sessionId, searchTerm, statusFilter),
    queryFn: () => getAllGradingCandidates({ session: sessionId, search: searchTerm || undefined, progress }),
    // No carrying of an earlier answer over to the next: until the server has
    // answered this one, the screen says it is searching. An answer left behind
    // is dropped, so going back to a filter never shows who stood there before.
    enabled: valid && narrowed,
    gcTime: 0,
  });
  // A search under way that has not answered, or failed, shows no rows and says
  // so, never the whole roster as though it were the result.
  const searchStatus: "idle" | "searching" | "failed" = !narrowed
    ? "idle"
    : searchQuery.data
      ? "idle"
      : searchQuery.isError
        ? "failed"
        : "searching";
  const filteredCandidates = useMemo(() => {
    if (!narrowed) return enrichedCandidates;
    const matching = new Set((searchQuery.data?.results ?? []).map((row) => row.id));
    return enrichedCandidates.filter((item) => matching.has(item.candidate.id));
  }, [narrowed, enrichedCandidates, searchQuery.data]);

  // The server's count (completed, outcome not finalised - see
  // with_session_progress), the same number Overview and Gradings show. A
  // decision can only be made once the session is locked, so the banner
  // waits for that.
  const awaitingDecisionCount = session?.decisions_open ? session.awaiting_decision_count : 0;

  // Who can be prepared, started or marked a no-show now is served on each
  // row, by the same rules the writes check.
  const unpreparedIds = enrichedCandidates
    .filter((item) => item.candidate.can_prepare_assessment)
    .map((item) => item.candidate.id);
  const preparedIds = enrichedCandidates.flatMap((item) => (item.assessment?.can_start ? [item.assessment.id] : []));
  const attendanceCandidates = enrichedCandidates
    .filter((item) => item.candidate.can_be_marked_absent)
    .map(toAttendanceCandidate);

  const status = recordStatus(id, sessionQuery);
  if (status || !session) {
    return (
      <RecordPage
        back={{ to: "/gradings", label: "Gradings" }}
        error={sessionQuery.error}
        failed="The grading session could not be loaded."
        label="Grading session"
        loading="Loading grading session…"
        missing="Grading session not found"
        status={status ?? "loading"}
        testId="gsd-page"
        onRetry={() => void sessionQuery.refetch()}
      />
    );
  }

  const handleAction = (action: SessionAction) => {
    menu.setOpen(false);
    setActionError(null);
    // The dropdown (and the menu item just clicked) unmounts in the same
    // render as the confirm modal mounting, so useDialogFocus would capture
    // document.body as "previously focused" unless focus is moved onto the
    // still-mounted trigger button before that happens.
    menu.buttonRef.current?.focus();
    setConfirm({ action, ...confirmDetails(action, session, session.candidate_count ?? 0) });
  };

  const handleConfirm = () => {
    if (!confirm) return;
    if (confirm.action === "DELETE") deleteSessionMutation.mutate();
    else if (confirm.action === "ARCHIVE" || confirm.action === "RESTORE") archiveMutation.mutate(confirm.action);
    else if (confirm.action === "CANCEL")
      updateSessionMutation.mutate({ status: "CANCELLED", cancellation_reason: cancellationReason });
    else if (confirm.action === "OPEN") updateSessionMutation.mutate({ status: "OPEN" });
    else if (confirm.action === "LOCK") updateSessionMutation.mutate({ status: "LOCKED" });
    else updateSessionMutation.mutate({ status: "COMPLETED" });
  };

  return (
    <section aria-labelledby="gsd-title" className="page" data-testid="gsd-page">
      <PageHeader
        back={{ to: "/gradings", label: "Gradings" }}
        title={session.title}
        titleId="gsd-title"
        titleRef={headingRef}
        tag={<SessionStatusBadge status={session.status} label={session.status_display} />}
        subtitle={<SessionFacts session={session} />}
        actions={
          <>
            {session.results_open && (
              <Link
                to={`/gradings/${session.id}/decisions`}
                className={buttonClass({ variant: "secondary" })}
                data-testid="gsd-final-decisions-btn"
              >
                Final decisions <ArrowRightIcon />
              </Link>
            )}
            {session.results_open && (
              <Link
                to={`/gradings/${session.id}/promotions`}
                className={buttonClass({ variant: "secondary" })}
                data-testid="gsd-promotion-ledger-btn"
              >
                Promotion ledger <ArrowRightIcon />
              </Link>
            )}
            {hasSessionActions && (
              <SessionActionsMenu
                session={session}
                user={currentUser}
                menu={menu}
                onAction={handleAction}
                onEditDetails={() => {
                  menu.setOpen(false);
                  // As handleAction: focus returns to the trigger, not the page, when the dialog closes.
                  menu.buttonRef.current?.focus();
                  detailsForm.reset();
                  setEditingDetails(true);
                }}
                preparingSummary={download.isPending}
                onDownloadSummary={() =>
                  download.mutate(() => downloadSessionSummary(session.id), {
                    onSettled: () => {
                      menu.setOpen(false);
                      menu.buttonRef.current?.focus();
                    },
                  })
                }
              />
            )}
            {session.roster_open && (
              <Link
                to={`/gradings/${session.id}/register`}
                className={buttonClass({ variant: "primary" })}
                data-testid="gsd-add-candidate-btn"
              >
                Add candidate <ArrowRightIcon />
              </Link>
            )}
          </>
        }
      />

      {actionError && <Alert onDismiss={() => setActionError(null)}>{actionError}</Alert>}
      {actionMessage && (
        <Alert tone="success" onDismiss={() => setActionMessage(null)}>
          {actionMessage}
        </Alert>
      )}

      <PdfDownloadNotice
        download={download}
        nameOf={(candidateId) =>
          enrichedCandidates.find((item) => item.candidate.id === candidateId)?.candidate.student_display_name
        }
        onRefresh={() => {
          void queryClient.invalidateQueries({ queryKey: keys.gradingSessions.detail(sessionId) });
          void queryClient.invalidateQueries({ queryKey: keys.gradingCandidates.session(sessionId) });
        }}
      />

      {session.archived_at && (
        <Alert tone="info" data-testid="gsd-archived-note">
          This session is archived, so it is left out of the list of gradings. Its results, decisions and promotions are
          kept.
        </Alert>
      )}

      <SessionLifecycle status={session.status} />

      {awaitingDecisionCount > 0 && (
        <Alert
          tone="warning"
          role="status"
          aria-label="Action required"
          icon={<WarningIcon size={18} />}
          action={
            <Link
              to={`/gradings/${session.id}/decisions`}
              className={buttonClass({ variant: "ghost", small: true })}
              data-testid="gsd-review-decisions-btn"
            >
              Review <ArrowRightIcon />
            </Link>
          }
        >
          {counted(awaitingDecisionCount, "candidate", "candidates")} awaiting final decision
        </Alert>
      )}

      <SessionCandidatesSection
        session={session}
        all={enrichedCandidates}
        shown={filteredCandidates}
        search={search}
        onSearch={setSearch}
        searchStatus={searchStatus}
        onRetrySearch={() => void searchQuery.refetch()}
        statusFilter={statusFilter}
        onStatusFilter={setStatusFilter}
        work={work}
        attendanceCount={attendanceCandidates.length}
        unpreparedIds={unpreparedIds}
        preparedIds={preparedIds}
        nextActionFor={(item) => nextActionFor(item, session)}
        onConfirmAttendance={() => {
          setActionError(null);
          work.attendance.setOpen(true);
        }}
        download={download}
      />

      <SessionNotes
        notes={session.notes}
        editable={session.can_edit_details}
        saving={updateSessionMutation.isPending}
        onSave={(notes, saved) => updateSessionMutation.mutate({ notes }, { onSuccess: saved })}
      />

      {editingDetails && (
        <SessionEditDialog
          session={session}
          form={detailsForm}
          saving={detailsMutation.isPending}
          onSave={(changes) => detailsMutation.mutate(changes)}
          onClose={() => setEditingDetails(false)}
        />
      )}

      {confirm && (
        <SessionConfirmDialog
          confirm={confirm}
          pending={confirmPending}
          reasonRequired={cancelReasonRequired}
          reason={cancellationReason}
          onReason={setCancellationReason}
          onConfirm={handleConfirm}
          onClose={() => setConfirm(null)}
        />
      )}

      <CandidateDialogs
        work={work}
        attendanceCandidates={attendanceCandidates}
        actionError={actionError}
        onAttendanceClose={() => {
          work.attendance.setOpen(false);
          setActionError(null);
        }}
      />
    </section>
  );
}
