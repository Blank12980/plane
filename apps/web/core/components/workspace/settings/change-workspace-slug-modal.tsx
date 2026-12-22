/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { observer } from "mobx-react";
import { AlertTriangle, CheckCircle2, Loader2 } from "lucide-react";
import { RESTRICTED_URLS } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import type { IWorkspace, IWorkspaceSlugAlias } from "@plane/types";
import { EModalPosition, EModalWidth, Input, ModalCore } from "@plane/ui";
import { validateSlug } from "@plane/utils";
// hooks
import { useWorkspace } from "@/hooks/store/use-workspace";
import { useUserSettings } from "@/hooks/store/user";
import { useAppRouter } from "@/hooks/use-app-router";
// services
import { WorkspaceService } from "@/services/workspace.service";

const workspaceService = new WorkspaceService();

type TAvailabilityState =
  | "idle"
  | "checking"
  | "available"
  | "own_alias"
  | "unavailable"
  | "invalid"
  | "restricted"
  | "same";

type Props = {
  isOpen: boolean;
  workspace: IWorkspace;
  promoteAlias?: IWorkspaceSlugAlias | null;
  onClose: () => void;
};

const normalizeSlug = (value: string) => value.trim().toLowerCase().replace(/\s+/g, "-");

export const ChangeWorkspaceSlugModal = observer(function ChangeWorkspaceSlugModal(props: Props) {
  const { isOpen, workspace, promoteAlias = null, onClose } = props;
  const { t } = useTranslation();
  const router = useAppRouter();
  const { changeWorkspaceSlug, makeSlugAliasPrimary } = useWorkspace();
  const { fetchCurrentUserSettings } = useUserSettings();

  const isPromoteMode = Boolean(promoteAlias);
  const [newSlug, setNewSlug] = useState(promoteAlias?.slug ?? "");
  const [confirmSlug, setConfirmSlug] = useState("");
  const [keepPreviousAsAlias, setKeepPreviousAsAlias] = useState(true);
  const [availability, setAvailability] = useState<TAvailabilityState>(isPromoteMode ? "own_alias" : "idle");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const normalizedNewSlug = normalizeSlug(newSlug);
  const normalizedConfirmSlug = normalizeSlug(confirmSlug);
  const host =
    typeof window !== "undefined" ? window.location.origin.replace(/^https?:\/\//, "") : "plane.gizmostudio.ru";

  useEffect(() => {
    if (isOpen) {
      setNewSlug(promoteAlias?.slug ?? "");
      setConfirmSlug("");
      setKeepPreviousAsAlias(true);
      setAvailability(promoteAlias ? "own_alias" : "idle");
      setSubmitError(null);
      setIsSubmitting(false);
    }
  }, [isOpen, promoteAlias]);

  useEffect(() => {
    if (!isOpen || isPromoteMode) return;
    if (!normalizedNewSlug) {
      setAvailability("idle");
      return;
    }
    if (normalizedNewSlug === workspace.slug.toLowerCase()) {
      setAvailability("same");
      return;
    }
    if (RESTRICTED_URLS.includes(normalizedNewSlug)) {
      setAvailability("restricted");
      return;
    }
    if (validateSlug(normalizedNewSlug) !== true || normalizedNewSlug.length > 48) {
      setAvailability("invalid");
      return;
    }

    let cancelled = false;
    setAvailability("checking");
    const timer = setTimeout(() => {
      void workspaceService
        .workspaceSlugCheck(normalizedNewSlug, {
          workspace_slug: workspace.slug,
          for_primary: true,
        })
        .then((res) => {
          if (cancelled) return undefined;
          if (res.status) {
            setAvailability(res.is_own_alias ? "own_alias" : "available");
          } else if (res.reason === "restricted") {
            setAvailability("restricted");
          } else if (res.reason === "invalid_format" || res.reason === "too_long") {
            setAvailability("invalid");
          } else {
            setAvailability("unavailable");
          }
          return undefined;
        })
        .catch(() => {
          if (!cancelled) setAvailability("unavailable");
        });
    }, 300);

    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [isOpen, isPromoteMode, normalizedNewSlug, workspace.slug]);

  const isSlugValid = availability === "available" || availability === "own_alias";
  const canSubmit = isSlugValid && normalizedConfirmSlug === normalizedNewSlug && !isSubmitting;

  const handleClose = () => {
    if (isSubmitting) return;
    onClose();
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canSubmit) return;

    setIsSubmitting(true);
    setSubmitError(null);
    try {
      const updated = promoteAlias
        ? await makeSlugAliasPrimary(workspace.slug, promoteAlias.id, {
            confirm_slug: normalizedConfirmSlug,
            keep_previous_as_alias: keepPreviousAsAlias,
          })
        : await changeWorkspaceSlug(workspace.slug, {
            new_slug: normalizedNewSlug,
            confirm_slug: normalizedConfirmSlug,
            keep_previous_as_alias: keepPreviousAsAlias,
          });

      await fetchCurrentUserSettings().catch((err: unknown) => {
        console.error("Failed to refresh user settings after workspace slug change", err);
      });

      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: t("workspace_settings.settings.general.url_management.change_modal.success_title"),
        message: t("workspace_settings.settings.general.url_management.change_modal.success_message", {
          slug: updated.slug,
        }),
      });
      onClose();
      router.replace(`/${updated.slug}/settings`);
    } catch (error: unknown) {
      const errObj = error as { error?: string } | undefined;
      setSubmitError(
        errObj?.error ?? t("workspace_settings.settings.general.url_management.change_modal.error_message")
      );
      setToast({
        type: TOAST_TYPE.ERROR,
        title: t("workspace_settings.settings.general.url_management.change_modal.error_title"),
        message: errObj?.error ?? t("workspace_settings.settings.general.url_management.change_modal.error_message"),
      });
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <ModalCore isOpen={isOpen} handleClose={handleClose} position={EModalPosition.CENTER} width={EModalWidth.XL}>
      <form onSubmit={(e) => void handleSubmit(e)} className="flex flex-col gap-5 p-6">
        <div className="flex items-start gap-3">
          <span className="grid size-10 shrink-0 place-items-center rounded-full bg-danger-subtle text-danger-primary">
            <AlertTriangle className="size-5" aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1 space-y-2">
            <h3 className="text-h5-medium text-primary">
              {isPromoteMode
                ? t("workspace_settings.settings.general.url_management.change_modal.promote_title")
                : t("workspace_settings.settings.general.url_management.change_modal.title")}
            </h3>
            <div className="rounded-md border border-danger-subtle bg-danger-subtle/50 p-3 text-caption-md-regular text-primary">
              <p className="font-medium text-danger-primary">
                {t("workspace_settings.settings.general.url_management.change_modal.warning_title")}
              </p>
              <ul className="mt-1.5 list-disc space-y-1 pl-4 text-secondary">
                <li>{t("workspace_settings.settings.general.url_management.change_modal.warning_items.sessions")}</li>
                <li>
                  {t("workspace_settings.settings.general.url_management.change_modal.warning_items.integrations")}
                </li>
                <li>{t("workspace_settings.settings.general.url_management.change_modal.warning_items.redirects")}</li>
              </ul>
            </div>
          </div>
        </div>

        <div className="space-y-4">
          <div className="flex flex-col gap-1.5">
            <span className="text-body-sm-medium text-tertiary">
              {t("workspace_settings.settings.general.url_management.change_modal.current_url")}
            </span>
            <div className="rounded-md border border-subtle bg-layer-1 px-3 py-2 text-body-xs-regular text-secondary">
              {host}/{workspace.slug}
            </div>
          </div>

          <div className="flex flex-col gap-1.5">
            <label htmlFor="new-workspace-slug" className="text-body-sm-medium text-tertiary">
              {t("workspace_settings.settings.general.url_management.change_modal.new_url")}
            </label>
            <div className="flex items-center rounded-md border border-subtle bg-layer-2 px-3">
              <span className="text-body-xs-regular whitespace-nowrap text-secondary">{host}/</span>
              <Input
                id="new-workspace-slug"
                name="new_slug"
                type="text"
                value={newSlug}
                onChange={(e) => setNewSlug(normalizeSlug(e.target.value))}
                placeholder="gizmo"
                maxLength={48}
                disabled={isPromoteMode || isSubmitting}
                className="block w-full rounded-md border-none bg-transparent !px-0 py-2 text-body-xs-regular"
                autoComplete="off"
              />
            </div>
            {availability === "checking" && (
              <p className="flex items-center gap-1.5 text-caption-sm-regular text-secondary">
                <Loader2 className="size-3.5 animate-spin" />
                {t("workspace_settings.settings.general.url_management.change_modal.checking")}
              </p>
            )}
            {availability === "available" && (
              <p className="flex items-center gap-1.5 text-caption-sm-regular text-success-primary">
                <CheckCircle2 className="size-3.5" />
                {t("workspace_settings.settings.general.url_management.change_modal.available")}
              </p>
            )}
            {availability === "own_alias" && (
              <p className="flex items-center gap-1.5 text-caption-sm-regular text-success-primary">
                <CheckCircle2 className="size-3.5" />
                {t("workspace_settings.settings.general.url_management.change_modal.own_alias_available")}
              </p>
            )}
            {availability === "unavailable" && (
              <p className="text-caption-sm-regular text-danger-primary">
                {t("workspace_settings.settings.general.url_management.change_modal.unavailable")}
              </p>
            )}
            {availability === "invalid" && (
              <p className="text-caption-sm-regular text-danger-primary">
                {t("workspace_settings.settings.general.url_management.change_modal.invalid_format")}
              </p>
            )}
            {availability === "restricted" && (
              <p className="text-caption-sm-regular text-danger-primary">
                {t("workspace_settings.settings.general.url_management.change_modal.restricted")}
              </p>
            )}
            {availability === "same" && (
              <p className="text-caption-sm-regular text-secondary">
                {t("workspace_settings.settings.general.url_management.change_modal.same_as_current")}
              </p>
            )}
          </div>

          <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-subtle bg-layer-1 p-3 text-body-xs-regular text-primary">
            <input
              type="checkbox"
              checked={keepPreviousAsAlias}
              onChange={(e) => setKeepPreviousAsAlias(e.target.checked)}
              disabled={isSubmitting}
              className="accent-accent-primary mt-0.5 size-4 rounded border-subtle"
            />
            <span>
              {t("workspace_settings.settings.general.url_management.change_modal.keep_previous", {
                slug: workspace.slug,
              })}
            </span>
          </label>

          <div className="flex flex-col gap-1.5">
            <label htmlFor="confirm-workspace-slug" className="text-body-sm-medium text-tertiary">
              {t("workspace_settings.settings.general.url_management.change_modal.confirm_label")}{" "}
              <span className="font-mono text-primary">{normalizedNewSlug || "..."}</span>
            </label>
            <Input
              id="confirm-workspace-slug"
              name="confirm_slug"
              type="text"
              value={confirmSlug}
              onChange={(e) => setConfirmSlug(e.target.value)}
              placeholder={t("workspace_settings.settings.general.url_management.change_modal.confirm_placeholder", {
                slug: normalizedNewSlug || workspace.slug,
              })}
              disabled={!isSlugValid || isSubmitting}
              className="w-full rounded-md"
              autoComplete="off"
            />
          </div>

          {submitError && (
            <p className="text-caption-sm-regular text-danger-primary" role="alert">
              {submitError}
            </p>
          )}
        </div>

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="secondary" size="lg" type="button" onClick={handleClose} disabled={isSubmitting}>
            {t("cancel")}
          </Button>
          <Button variant="error-fill" size="lg" type="submit" disabled={!canSubmit} loading={isSubmitting}>
            {isSubmitting
              ? t("workspace_settings.settings.general.url_management.change_modal.submitting")
              : t("workspace_settings.settings.general.url_management.change_modal.submit")}
          </Button>
        </div>
      </form>
    </ModalCore>
  );
});
