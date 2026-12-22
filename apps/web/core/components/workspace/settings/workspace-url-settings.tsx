/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import { ArrowRightLeft, Copy, Link2, Plus, Trash2 } from "lucide-react";
import { RESTRICTED_URLS } from "@plane/constants";
import { useTranslation } from "@plane/i18n";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import type { IWorkspace, IWorkspaceSlugAlias } from "@plane/types";
import { AlertModalCore, Input, ToggleSwitch } from "@plane/ui";
import { cn, copyTextToClipboard, validateSlug } from "@plane/utils";
// hooks
import { useWorkspace } from "@/hooks/store/use-workspace";
// local imports
import { ChangeWorkspaceSlugModal } from "./change-workspace-slug-modal";

type Props = {
  workspace: IWorkspace;
  isAdmin: boolean;
};

const normalizeSlug = (value: string) => value.trim().toLowerCase().replace(/\s+/g, "-");

export const WorkspaceUrlSettings = observer(function WorkspaceUrlSettings(props: Props) {
  const { workspace, isAdmin } = props;
  const { t } = useTranslation();
  const { createSlugAlias, updateSlugAlias, deleteSlugAlias } = useWorkspace();

  const [isChangeModalOpen, setIsChangeModalOpen] = useState(false);
  const [promoteAlias, setPromoteAlias] = useState<IWorkspaceSlugAlias | null>(null);
  const [aliasToDelete, setAliasToDelete] = useState<IWorkspaceSlugAlias | null>(null);
  const [newAliasSlug, setNewAliasSlug] = useState("");
  const [aliasError, setAliasError] = useState<string | null>(null);
  const [isAddingAlias, setIsAddingAlias] = useState(false);
  const [togglingAliasId, setTogglingAliasId] = useState<string | null>(null);
  const [isDeletingAlias, setIsDeletingAlias] = useState(false);

  const origin = typeof window !== "undefined" ? window.location.origin : "https://plane.gizmostudio.ru";
  const host = origin.replace(/^https?:\/\//, "");
  const aliases = workspace.aliases ?? [];
  const exampleAlias = aliases[0]?.slug ?? "pm-bogatyreva";

  const handleCopy = (slug: string) => {
    void copyTextToClipboard(`${origin}/${slug}`)
      .then(() => {
        setToast({
          type: TOAST_TYPE.SUCCESS,
          title: t("workspace_settings.settings.general.url_management.copied"),
        });
        return undefined;
      })
      .catch((error: unknown) => {
        console.error("Failed to copy workspace URL", error);
      });
  };

  const handleAddAlias = async (event: React.FormEvent) => {
    event.preventDefault();
    const normalized = normalizeSlug(newAliasSlug);
    if (!normalized) {
      setAliasError(t("workspace_settings.settings.general.url_management.change_modal.invalid_format"));
      return;
    }
    if (normalized === workspace.slug.toLowerCase()) {
      setAliasError(t("workspace_settings.settings.general.url_management.change_modal.same_as_current"));
      return;
    }
    if (RESTRICTED_URLS.includes(normalized)) {
      setAliasError(t("workspace_settings.settings.general.url_management.change_modal.restricted"));
      return;
    }
    if (validateSlug(normalized) !== true || normalized.length > 48) {
      setAliasError(t("workspace_settings.settings.general.url_management.change_modal.invalid_format"));
      return;
    }

    setAliasError(null);
    setIsAddingAlias(true);
    try {
      await createSlugAlias(workspace.slug, { slug: normalized, is_active: true });
      setNewAliasSlug("");
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: t("workspace_settings.settings.general.url_management.toast.added"),
      });
    } catch (error: unknown) {
      const errObj = error as { error?: string } | undefined;
      setAliasError(errObj?.error ?? t("workspace_settings.settings.general.url_management.toast.error"));
    } finally {
      setIsAddingAlias(false);
    }
  };

  const handleToggleAlias = async (alias: IWorkspaceSlugAlias) => {
    setTogglingAliasId(alias.id);
    try {
      await updateSlugAlias(workspace.slug, alias.id, { is_active: !alias.is_active });
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: t("workspace_settings.settings.general.url_management.toast.updated"),
      });
    } catch {
      setToast({
        type: TOAST_TYPE.ERROR,
        title: t("workspace_settings.settings.general.url_management.toast.error"),
      });
    } finally {
      setTogglingAliasId(null);
    }
  };

  const handleDeleteAlias = async () => {
    if (!aliasToDelete) return;
    setIsDeletingAlias(true);
    try {
      await deleteSlugAlias(workspace.slug, aliasToDelete.id);
      setAliasToDelete(null);
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: t("workspace_settings.settings.general.url_management.toast.deleted"),
      });
    } catch {
      setToast({
        type: TOAST_TYPE.ERROR,
        title: t("workspace_settings.settings.general.url_management.toast.error"),
      });
    } finally {
      setIsDeletingAlias(false);
    }
  };

  return (
    <section className="flex flex-col gap-5 rounded-lg border border-subtle bg-surface-1 p-5">
      <ChangeWorkspaceSlugModal
        isOpen={isChangeModalOpen || Boolean(promoteAlias)}
        workspace={workspace}
        promoteAlias={promoteAlias}
        onClose={() => {
          setIsChangeModalOpen(false);
          setPromoteAlias(null);
        }}
      />

      <AlertModalCore
        isOpen={Boolean(aliasToDelete)}
        handleClose={() => setAliasToDelete(null)}
        handleSubmit={() => void handleDeleteAlias()}
        isSubmitting={isDeletingAlias}
        title={t("workspace_settings.settings.general.url_management.delete_modal.title")}
        primaryButtonText={{
          loading: t("deleting"),
          default: t("workspace_settings.settings.general.url_management.delete_modal.confirm"),
        }}
        secondaryButtonText={t("cancel")}
        content={t("workspace_settings.settings.general.url_management.delete_modal.description", {
          slug: aliasToDelete?.slug ?? "",
          primary: workspace.slug,
        })}
      />

      <div className="flex items-start justify-between gap-4">
        <div className="space-y-1">
          <h3 className="flex items-center gap-2 text-body-md-semibold text-primary">
            <Link2 className="size-4 text-tertiary" aria-hidden="true" />
            {t("workspace_settings.settings.general.url_management.title")}
          </h3>
          <p className="text-caption-md-regular text-tertiary">
            {t("workspace_settings.settings.general.url_management.description")}
          </p>
        </div>
      </div>

      {/* Primary URL */}
      <div className="flex flex-col gap-2 rounded-md border border-subtle bg-layer-2 p-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0 space-y-0.5">
          <div className="text-caption-sm-medium text-tertiary">
            {t("workspace_settings.settings.general.url_management.primary_url")}
          </div>
          <div className="font-mono truncate text-body-sm-medium text-primary">
            {host}/{workspace.slug}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            type="button"
            onClick={() => handleCopy(workspace.slug)}
            aria-label={t("workspace_settings.settings.general.url_management.copy_url")}
          >
            <Copy className="size-3.5" />
            {t("workspace_settings.settings.general.url_management.copy_url")}
          </Button>
          {isAdmin && (
            <Button
              variant="primary"
              size="sm"
              type="button"
              onClick={() => {
                setPromoteAlias(null);
                setIsChangeModalOpen(true);
              }}
            >
              {t("workspace_settings.settings.general.url_management.change_primary")}
            </Button>
          )}
        </div>
      </div>

      {/* Additional URLs / Redirect Aliases */}
      <div className="space-y-3">
        <div className="space-y-1">
          <h4 className="text-body-sm-medium text-primary">
            {t("workspace_settings.settings.general.url_management.aliases_title")}
          </h4>
          <p className="font-mono text-caption-sm-regular text-tertiary">
            {t("workspace_settings.settings.general.url_management.aliases_example", {
              alias: exampleAlias,
              primary: workspace.slug,
            })}
          </p>
        </div>

        {aliases.length === 0 ? (
          <div className="rounded-md border border-dashed border-subtle bg-layer-1 px-4 py-3 text-body-xs-regular text-tertiary">
            {t("workspace_settings.settings.general.url_management.aliases_empty")}
          </div>
        ) : (
          <div className="divide-y divide-subtle rounded-md border border-subtle bg-layer-1">
            {aliases.map((alias) => (
              <div
                key={alias.id}
                className="flex flex-col gap-3 px-4 py-3 md:flex-row md:items-center md:justify-between"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  <span className="font-mono truncate text-body-xs-medium text-primary">
                    {host}/{alias.slug}
                  </span>
                  <span
                    className={cn(
                      "shrink-0 rounded-full px-2 py-0.5 text-caption-sm-medium",
                      alias.is_active ? "bg-success-subtle text-success-primary" : "bg-layer-2 text-tertiary"
                    )}
                  >
                    {alias.is_active
                      ? t("workspace_settings.settings.general.url_management.active")
                      : t("workspace_settings.settings.general.url_management.inactive")}
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant="ghost"
                    size="sm"
                    type="button"
                    onClick={() => handleCopy(alias.slug)}
                    aria-label={t("workspace_settings.settings.general.url_management.copy_url")}
                  >
                    <Copy className="size-3.5" />
                  </Button>
                  {isAdmin && (
                    <>
                      <div
                        className="flex items-center gap-1.5"
                        title={t("workspace_settings.settings.general.url_management.toggle_label")}
                      >
                        <ToggleSwitch
                          value={alias.is_active}
                          onChange={() => void handleToggleAlias(alias)}
                          disabled={togglingAliasId === alias.id}
                          size="sm"
                        />
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        type="button"
                        onClick={() => {
                          setIsChangeModalOpen(false);
                          setPromoteAlias(alias);
                        }}
                      >
                        <ArrowRightLeft className="size-3.5" />
                        {t("workspace_settings.settings.general.url_management.make_primary")}
                      </Button>
                      <Button
                        variant="error-outline"
                        size="sm"
                        type="button"
                        onClick={() => setAliasToDelete(alias)}
                        aria-label={t("workspace_settings.settings.general.url_management.delete_alias")}
                      >
                        <Trash2 className="size-3.5" />
                      </Button>
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}

        {isAdmin && (
          <form onSubmit={(e) => void handleAddAlias(e)} className="flex flex-col gap-2 pt-1">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
              <div className="flex flex-1 items-center rounded-md border border-subtle bg-layer-2 px-3">
                <span className="text-body-xs-regular whitespace-nowrap text-secondary">{host}/</span>
                <Input
                  type="text"
                  name="new_alias_slug"
                  value={newAliasSlug}
                  onChange={(e) => {
                    setNewAliasSlug(normalizeSlug(e.target.value));
                    if (aliasError) setAliasError(null);
                  }}
                  placeholder={t("workspace_settings.settings.general.url_management.add_placeholder")}
                  maxLength={48}
                  disabled={isAddingAlias}
                  className="block w-full rounded-md border-none bg-transparent !px-0 py-2 text-body-xs-regular"
                  autoComplete="off"
                />
              </div>
              <Button variant="secondary" size="lg" type="submit" disabled={!newAliasSlug.trim() || isAddingAlias}>
                <Plus className="size-4" />
                {isAddingAlias
                  ? t("workspace_settings.settings.general.url_management.adding")
                  : t("workspace_settings.settings.general.url_management.add_button")}
              </Button>
            </div>
            {aliasError && (
              <p className="text-caption-sm-regular text-danger-primary" role="alert">
                {aliasError}
              </p>
            )}
          </form>
        )}
      </div>
    </section>
  );
});
