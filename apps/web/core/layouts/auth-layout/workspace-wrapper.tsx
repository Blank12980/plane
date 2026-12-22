/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useMemo, type ReactNode } from "react";
import { observer } from "mobx-react";
import Link from "next/link";
import { useParams, usePathname } from "next/navigation";
import useSWR from "swr";
// ui
import { LogOut } from "lucide-react";
import { EUserPermissions, EUserPermissionsLevel } from "@plane/constants";
import { Button, getButtonStyling } from "@plane/propel/button";
import { PlaneLogo } from "@plane/propel/icons";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { Tooltip } from "@plane/propel/tooltip";
import { cn } from "@plane/utils";
// assets
import WorkSpaceNotAvailable from "@/app/assets/workspace/workspace-not-available.png?url";
// components
import { LogoSpinner } from "@/components/common/logo-spinner";
// constants
import {
  WORKSPACE_MEMBERS,
  WORKSPACE_PARTIAL_PROJECTS,
  WORKSPACE_MEMBER_ME_INFORMATION,
  WORKSPACE_PROJECTS_ROLES_INFORMATION,
  WORKSPACE_FAVORITE,
  WORKSPACE_STATES,
  WORKSPACE_SIDEBAR_PREFERENCES,
  WORKSPACE_PROJECT_NAVIGATION_PREFERENCES,
} from "@/constants/fetch-keys";
// helpers
import { canClientAccessWorkspacePath } from "@/helpers/client-access";
import { buildCanonicalWorkspacePath, findWorkspaceBySlugOrAlias } from "@/helpers/workspace-redirect";
// hooks
import { useFavorite } from "@/hooks/store/use-favorite";
import { useMember } from "@/hooks/store/use-member";
import { useProject } from "@/hooks/store/use-project";
import { useProjectState } from "@/hooks/store/use-project-state";
import { useWorkspace } from "@/hooks/store/use-workspace";
import { useUser, useUserPermissions } from "@/hooks/store/user";
import { usePlatformOS } from "@/hooks/use-platform-os";
import { useAppRouter } from "@/hooks/use-app-router";
// services
import { WorkspaceService } from "@/services/workspace.service";

interface IWorkspaceAuthWrapper {
  children: ReactNode;
  isLoading?: boolean;
}

const workspaceService = new WorkspaceService();

export const WorkspaceAuthWrapper = observer(function WorkspaceAuthWrapper(props: IWorkspaceAuthWrapper) {
  const { children, isLoading: isParentLoading = false } = props;
  // router params
  const { workspaceSlug } = useParams();
  const slugString = workspaceSlug?.toString() ?? "";
  const pathname = usePathname();
  const router = useAppRouter();
  // store hooks
  const { signOut, data: currentUser } = useUser();
  const { fetchPartialProjects } = useProject();
  const { fetchFavorite } = useFavorite();
  const {
    workspace: { fetchWorkspaceMembers },
  } = useMember();
  const { workspaces, fetchWorkspaces, fetchSidebarNavigationPreferences, fetchProjectNavigationPreferences } =
    useWorkspace();
  const { isMobile } = usePlatformOS();
  const { loader, workspaceInfoBySlug, fetchUserWorkspaceInfo, fetchUserProjectPermissions, allowPermissions } =
    useUserPermissions();
  const { fetchWorkspaceStates } = useProjectState();
  // derived values
  const canPerformWorkspaceMemberActions = allowPermissions(
    [EUserPermissions.ADMIN, EUserPermissions.MEMBER],
    EUserPermissionsLevel.WORKSPACE
  );
  const allWorkspaces = workspaces ? Object.values(workspaces) : undefined;
  const matchedWorkspace = useMemo(() => findWorkspaceBySlugOrAlias(workspaces, slugString), [workspaces, slugString]);
  const isKnownAlias = Boolean(matchedWorkspace?.isAlias);
  const currentWorkspace = matchedWorkspace && !matchedWorkspace.isAlias ? matchedWorkspace.workspace : undefined;
  const currentWorkspaceInfo = slugString && !isKnownAlias ? workspaceInfoBySlug(slugString) : undefined;
  const activeSlug = currentWorkspace ? slugString : null;
  const isClient =
    !currentUser?.is_instance_admin && !!currentWorkspaceInfo && currentWorkspaceInfo.role === EUserPermissions.CLIENT;
  const redirectClient = isClient && !canClientAccessWorkspacePath(pathname, slugString);

  // Redirect known alias URLs directly from the client store without firing workspace SWR requests
  useEffect(() => {
    if (!matchedWorkspace?.isAlias || !slugString) return;
    const search = typeof window !== "undefined" ? window.location.search : "";
    const hash = typeof window !== "undefined" ? window.location.hash : "";
    const target = buildCanonicalWorkspacePath(pathname, slugString, matchedWorkspace.workspace.slug, search, hash);
    if (target) {
      router.replace(target);
    }
  }, [matchedWorkspace, slugString, pathname, router]);

  useEffect(() => {
    if (redirectClient && slugString) router.replace(`/${slugString}/client`);
  }, [redirectClient, router, slugString]);

  // Fallback server resolution if the slug is not yet in the client store (e.g. direct deep link to a newly added alias)
  const shouldResolveSlug = Boolean(allWorkspaces && !matchedWorkspace && !currentWorkspaceInfo && slugString);
  const { data: resolvedSlug, isLoading: isResolvingSlug } = useSWR(
    shouldResolveSlug ? ["WORKSPACE_SLUG_RESOLVE", slugString] : null,
    () => workspaceService.resolveWorkspaceSlug(slugString),
    {
      revalidateIfStale: false,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    }
  );

  useEffect(() => {
    if (!resolvedSlug?.canonical_slug || !resolvedSlug.is_alias || !slugString) return;
    const search = typeof window !== "undefined" ? window.location.search : "";
    const hash = typeof window !== "undefined" ? window.location.hash : "";
    const target = buildCanonicalWorkspacePath(pathname, slugString, resolvedSlug.canonical_slug, search, hash);
    if (target) {
      void fetchWorkspaces().catch((error: unknown) => {
        console.error("Failed to refresh workspaces during alias redirect", error);
      });
      router.replace(target);
    }
  }, [resolvedSlug, slugString, pathname, router, fetchWorkspaces]);

  // fetching user workspace information
  useSWR(
    activeSlug ? WORKSPACE_MEMBER_ME_INFORMATION(activeSlug) : null,
    activeSlug ? () => fetchUserWorkspaceInfo(activeSlug) : null,
    { revalidateIfStale: false, revalidateOnFocus: false }
  );
  useSWR(
    activeSlug ? WORKSPACE_PROJECTS_ROLES_INFORMATION(activeSlug) : null,
    activeSlug ? () => fetchUserProjectPermissions(activeSlug) : null,
    { revalidateIfStale: false, revalidateOnFocus: false }
  );

  // fetching workspace projects
  useSWR(
    activeSlug ? WORKSPACE_PARTIAL_PROJECTS(activeSlug) : null,
    activeSlug ? () => fetchPartialProjects(activeSlug) : null,
    { revalidateIfStale: false, revalidateOnFocus: false }
  );
  // fetch workspace members
  useSWR(
    activeSlug ? WORKSPACE_MEMBERS(activeSlug) : null,
    activeSlug ? () => fetchWorkspaceMembers(activeSlug) : null,
    { revalidateIfStale: false, revalidateOnFocus: false }
  );
  // fetch workspace favorite
  useSWR(
    activeSlug && canPerformWorkspaceMemberActions ? WORKSPACE_FAVORITE(activeSlug) : null,
    activeSlug && canPerformWorkspaceMemberActions ? () => fetchFavorite(activeSlug) : null,
    { revalidateIfStale: false, revalidateOnFocus: false }
  );
  // fetch workspace states
  useSWR(activeSlug ? WORKSPACE_STATES(activeSlug) : null, activeSlug ? () => fetchWorkspaceStates(activeSlug) : null, {
    revalidateIfStale: false,
    revalidateOnFocus: false,
  });

  // fetch workspace sidebar preferences
  useSWR(
    activeSlug ? WORKSPACE_SIDEBAR_PREFERENCES(activeSlug) : null,
    activeSlug ? () => fetchSidebarNavigationPreferences(activeSlug) : null,
    { revalidateIfStale: false, revalidateOnFocus: false }
  );

  // fetch workspace project navigation preferences
  useSWR(
    activeSlug ? WORKSPACE_PROJECT_NAVIGATION_PREFERENCES(activeSlug) : null,
    activeSlug ? () => fetchProjectNavigationPreferences(activeSlug) : null,
    { revalidateIfStale: false, revalidateOnFocus: false }
  );

  const handleSignOut = async () => {
    await signOut().catch(() =>
      setToast({
        type: TOAST_TYPE.ERROR,
        title: "Ошибка!",
        message: "Не удалось выйти. Попробуйте ещё раз.",
      })
    );
  };

  // if list of workspaces are not there, redirecting via alias, or resolving alias on backend, show spinner
  if (
    isParentLoading ||
    allWorkspaces === undefined ||
    loader ||
    isKnownAlias ||
    (shouldResolveSlug && (isResolvingSlug || resolvedSlug?.is_alias))
  ) {
    return (
      <div className="grid h-full place-items-center rounded-lg border border-subtle p-4">
        <div className="flex flex-col items-center gap-3 text-center">
          <LogoSpinner />
        </div>
      </div>
    );
  }

  // if workspaces are there and we are trying to access the workspace that we are not part of then show the existing workspaces
  if (currentWorkspace === undefined && !currentWorkspaceInfo) {
    return (
      <div className="relative flex h-full w-full flex-col items-center justify-center bg-surface-2">
        <div className="relative container mx-auto flex h-full w-full flex-col overflow-hidden overflow-y-auto px-5 py-14 md:px-0">
          <div className="relative flex flex-shrink-0 items-center justify-between gap-4">
            <div className="z-10 flex-shrink-0 bg-surface-2 py-4">
              <PlaneLogo className="h-9 w-auto text-primary" />
            </div>
            <div className="relative flex items-center gap-2">
              <div className="text-13 font-medium">{currentUser?.email}</div>
              <button
                type="button"
                className="relative flex h-6 w-6 flex-shrink-0 cursor-pointer items-center justify-center overflow-hidden rounded-sm hover:bg-layer-1"
                onClick={handleSignOut}
                aria-label="Sign out"
              >
                <Tooltip tooltipContent={"Sign out"} position="top" className="ml-2" isMobile={isMobile}>
                  <LogOut size={14} />
                </Tooltip>
              </button>
            </div>
          </div>
          <div className="relative flex h-full w-full flex-grow flex-col items-center justify-center space-y-3">
            <div className="relative flex-shrink-0">
              <img src={WorkSpaceNotAvailable} className="h-[220px] object-contain object-center" alt="Gizmo logo" />
            </div>
            <h3 className="text-center text-16 font-semibold">Рабочее пространство не найдено</h3>
            <p className="text-center text-13 text-secondary">
              No workspace found with the URL. It may not exist or you lack authorization to view it.
            </p>
            <div className="flex items-center justify-center gap-2 pt-4">
              {allWorkspaces && allWorkspaces.length > 0 && (
                <Link href="/" className={cn(getButtonStyling("primary", "base"))}>
                  Go Home
                </Link>
              )}
              {allWorkspaces?.length > 0 && (
                <Link href="/settings/profile/general/" className={cn(getButtonStyling("secondary", "base"))}>
                  Visit Profile
                </Link>
              )}
              {allWorkspaces && allWorkspaces.length === 0 && (
                <Link href="/create-workspace/" className={cn(getButtonStyling("secondary", "base"))}>
                  Create new workspace
                </Link>
              )}
            </div>
          </div>

          <div className="absolute top-0 bottom-0 left-4 w-0 bg-layer-1 md:w-0.5" />
        </div>
      </div>
    );
  }

  // while user does not have access to view that workspace
  if (currentWorkspaceInfo === undefined) {
    return (
      <div className={`h-screen w-full overflow-hidden bg-surface-1`}>
        <div className="grid h-full place-items-center p-4">
          <div className="space-y-8 text-center">
            <div className="space-y-2">
              <h3 className="text-16 font-semibold">Нет доступа</h3>
              <p className="mx-auto w-1/2 text-13 text-secondary">
                Вы не участник этого рабочего пространства. Попросите администратора отправить приглашение или проверьте
                входящие приглашения.
              </p>
            </div>
            <div className="flex items-center justify-center gap-2">
              <Link href="/invitations">
                <span>
                  <Button variant="secondary">Проверить приглашения</Button>
                </span>
              </Link>
              <Link href="/create-workspace">
                <span>
                  <Button variant="primary">Создать рабочее пространство</Button>
                </span>
              </Link>
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (redirectClient) return <LogoSpinner />;
  return <>{children}</>;
});
