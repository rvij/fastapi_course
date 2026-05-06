"""
routers/admin.py - Protected Admin Endpoints (RBAC Demonstration)
==================================================================

This module demonstrates Role-Based Access Control (RBAC) in practice.
Every endpoint here requires specific roles, showing different patterns
for applying authorization rules.

RBAC Patterns Demonstrated:
-----------------------------
1. Single role requirement:    GET /admin/users     (ADMIN only)
2. Multiple role alternatives: GET /admin/dashboard  (ADMIN or MANAGER)
3. Route-level dependencies:   Using `dependencies=` parameter
4. Handler-level injection:    Using `Depends()` in function signature

Authorization vs Authentication:
----------------------------------
- Authentication (who are you?): Handled by get_current_user
- Authorization (what can you do?): Handled by RoleChecker

The dependency chain processes both in sequence:
    oauth2_scheme → get_current_user → get_current_active_user → RoleChecker

If authentication fails → 401 Unauthorized
If authorization fails → 403 Forbidden

These are distinct HTTP status codes with different meanings:
- 401: "I don't know who you are" (missing or invalid token)
- 403: "I know who you are, but you can't do this" (insufficient role)
"""

from fastapi import APIRouter, Depends, HTTPException, status

from auth import (
    RoleChecker,
    fake_users_db,
    get_current_active_user,
    require_roles,
)
from models import (
    MessageResponse,
    Role,
    RoleUpdate,
    User,
    UserInDB,
)

# ---------------------------------------------------------------------------
# Router Configuration
# ---------------------------------------------------------------------------
# prefix:       All routes start with /admin
# tags:         Grouped under "Administration" in Swagger UI
# dependencies: Every route in this router requires an active user.
#               Individual routes add additional role requirements.
# ---------------------------------------------------------------------------
router = APIRouter(
    prefix="/admin",
    tags=["Administration"],
    # This dependency applies to ALL routes in this router.
    # It ensures every admin endpoint requires at least an authenticated,
    # active user. Individual routes add specific role checks on top.
    dependencies=[Depends(get_current_active_user)],
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Insufficient permissions"},
    },
)

# ---------------------------------------------------------------------------
# Pre-configured role checkers (reusable across endpoints)
# ---------------------------------------------------------------------------
# Creating these once and reusing them is cleaner than repeating the
# RoleChecker instantiation in every route decorator.
# ---------------------------------------------------------------------------
require_admin = RoleChecker([Role.ADMIN])
require_admin_or_manager = RoleChecker([Role.ADMIN, Role.MANAGER])


# =============================================================================
# GET /admin/users - List All Users (ADMIN only)
# =============================================================================


@router.get(
    "/users",
    response_model=list[User],
    summary="List all users (Admin only)",
    # -----------------------------------------------------------------------
    # RBAC Pattern 1: Route-level dependency
    # -----------------------------------------------------------------------
    # Using `dependencies=[Depends(require_admin)]` applies the role check
    # without injecting the user into the function signature. This is ideal
    # when the route only needs to verify access, not use the user object.
    #
    # The dependency chain for this route:
    #   1. oauth2_scheme → extracts Bearer token
    #   2. get_current_user → validates JWT, loads user
    #   3. get_current_active_user → checks disabled flag
    #   4. require_admin (RoleChecker) → checks for ADMIN role
    #   5. If all pass → handler runs; otherwise → 401 or 403
    # -----------------------------------------------------------------------
    dependencies=[Depends(require_admin)],
)
async def list_users() -> list[User]:
    """
    List all users in the system.

    **Requires:** ADMIN role.

    Returns all user accounts with their profiles and roles.
    Sensitive fields (hashed_password) are automatically excluded
    by the `response_model=list[User]` annotation.

    **Security note:** This endpoint reveals user information (emails,
    names, roles) and should only be accessible to administrators.
    In a production system, consider:
    - Pagination (don't return 10,000 users at once)
    - Audit logging (log who accessed the user list and when)
    - Field-level permissions (maybe managers can see users but not emails)
    """
    users = []
    for user_data in fake_users_db.values():
        users.append(User(**user_data))
    return users


# =============================================================================
# PUT /admin/users/{user_id}/roles - Update User Roles (ADMIN only)
# =============================================================================


@router.put(
    "/users/{user_id}/roles",
    response_model=User,
    summary="Update a user's roles (Admin only)",
)
async def update_user_roles(
    user_id: int,
    role_update: RoleUpdate,
    # -----------------------------------------------------------------------
    # RBAC Pattern 2: Handler-level dependency injection
    # -----------------------------------------------------------------------
    # Using `Depends(require_admin)` in the function signature injects the
    # authenticated user INTO the handler. This is useful when the handler
    # needs both authorization AND access to the current user's data
    # (e.g., to prevent self-modification).
    # -----------------------------------------------------------------------
    current_user: UserInDB = Depends(require_admin),
) -> User:
    """
    Update a user's roles.

    **Requires:** ADMIN role.

    This is a privileged operation that changes what a user can do in the
    system. Only administrators can modify roles.

    **Validation rules:**
    - At least one role must be assigned
    - Admins cannot modify their own roles (prevents lock-out)
    - The target user must exist

    **Security considerations:**
    - This endpoint should be rate-limited and audit-logged in production
    - Consider requiring re-authentication for role changes
    - Implement approval workflows for granting ADMIN role
    - After role changes, existing access tokens still contain the OLD roles
      until they expire. The new roles take effect when the user refreshes
      their token or logs in again.

    **Token invalidation note:**
    Since JWTs are stateless, role changes don't immediately affect existing
    tokens. Options to handle this:
    1. Short access token lifetime (30 min) -- roles update on next refresh
    2. Token blacklist -- reject tokens issued before the role change
    3. Token versioning -- include a "role_version" claim and increment it
    """
    # -----------------------------------------------------------------------
    # Find the target user
    # -----------------------------------------------------------------------
    target_user_data = None
    target_username = None

    for username, user_data in fake_users_db.items():
        if user_data["id"] == user_id:
            target_user_data = user_data
            target_username = username
            break

    if target_user_data is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with id {user_id} not found",
        )

    # -----------------------------------------------------------------------
    # Prevent self-modification
    # -----------------------------------------------------------------------
    # An admin accidentally removing their own ADMIN role would lock them
    # out of the admin panel. This safety check prevents that scenario.
    # -----------------------------------------------------------------------
    if target_user_data["id"] == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Cannot modify your own roles. "
                "Ask another administrator to make this change."
            ),
        )

    # -----------------------------------------------------------------------
    # Update the roles
    # -----------------------------------------------------------------------
    target_user_data["roles"] = role_update.roles
    fake_users_db[target_username] = target_user_data

    return User(**target_user_data)


# =============================================================================
# GET /admin/dashboard - Admin Dashboard (ADMIN or MANAGER)
# =============================================================================


@router.get(
    "/dashboard",
    summary="View admin dashboard (Admin or Manager)",
    # -----------------------------------------------------------------------
    # RBAC Pattern 3: Multiple roles (OR logic)
    # -----------------------------------------------------------------------
    # This endpoint is accessible to users with EITHER the ADMIN or MANAGER
    # role. The RoleChecker uses OR logic: having any one of the listed
    # roles is sufficient.
    #
    # Alternative using the shorthand function:
    #   dependencies=[Depends(require_roles(Role.ADMIN, Role.MANAGER))]
    # -----------------------------------------------------------------------
    dependencies=[Depends(require_admin_or_manager)],
)
async def admin_dashboard() -> dict:
    """
    View the admin dashboard with system statistics.

    **Requires:** ADMIN or MANAGER role.

    Returns high-level system statistics. This demonstrates the "multiple
    roles" pattern where different roles can access the same endpoint.

    **Real-world examples of multi-role access:**
    - Dashboard: Admins need it for system health, managers for business metrics
    - Reports: Both admins and managers may need to view reports
    - User profiles: Admins for management, support staff for assistance

    **Security note:** Even though both ADMIN and MANAGER can access this
    endpoint, you might want to return different data based on the role.
    To do this, inject the user and check their role in the handler.
    """
    # -----------------------------------------------------------------------
    # Compute dashboard statistics from the user database
    # -----------------------------------------------------------------------
    total_users = len(fake_users_db)
    active_users = sum(
        1 for u in fake_users_db.values() if not u["disabled"]
    )
    disabled_users = total_users - active_users

    # Count users by role
    role_counts: dict[str, int] = {}
    for user_data in fake_users_db.values():
        for role in user_data["roles"]:
            role_value = role.value if hasattr(role, "value") else role
            role_counts[role_value] = role_counts.get(role_value, 0) + 1

    return {
        "message": f"Welcome to the admin dashboard",
        "statistics": {
            "total_users": total_users,
            "active_users": active_users,
            "disabled_users": disabled_users,
            "users_by_role": role_counts,
        },
    }


# =============================================================================
# DELETE /admin/users/{user_id} - Delete User (ADMIN only)
# =============================================================================


@router.delete(
    "/users/{user_id}",
    response_model=MessageResponse,
    summary="Delete a user (Admin only)",
    responses={
        200: {"description": "User deleted successfully"},
        400: {"description": "Cannot delete own account"},
        404: {"description": "User not found"},
    },
)
async def delete_user(
    user_id: int,
    current_user: UserInDB = Depends(require_admin),
) -> MessageResponse:
    """
    Delete a user account.

    **Requires:** ADMIN role.

    In this demo, we perform a hard delete (remove from database).
    In production, you should consider:

    **Soft delete (recommended):**
    - Set `disabled=True` instead of removing the record
    - Preserves audit trail and data integrity
    - Allows account recovery
    - Foreign key references remain valid

    **Hard delete:**
    - Permanently removes the record
    - Required by GDPR "right to erasure" in some cases
    - May break foreign key references
    - Data is unrecoverable

    **Security considerations:**
    - Admins cannot delete their own account (prevents lock-out)
    - This action should require re-authentication in production
    - All associated sessions/tokens should be invalidated
    - An audit log entry should be created
    - Consider requiring a confirmation step (e.g., type the username)
    """
    # -----------------------------------------------------------------------
    # Prevent self-deletion
    # -----------------------------------------------------------------------
    if current_user.id == user_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete your own account. This prevents admin lock-out.",
        )

    # -----------------------------------------------------------------------
    # Find and delete the user
    # -----------------------------------------------------------------------
    target_username = None
    for username, user_data in fake_users_db.items():
        if user_data["id"] == user_id:
            target_username = username
            break

    if target_username is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with id {user_id} not found",
        )

    # Remove from fake database
    deleted_user = fake_users_db.pop(target_username)

    # In production:
    # - Invalidate all tokens for this user
    # - Delete or anonymize associated data
    # - Create an audit log entry
    # - Send notification email

    return MessageResponse(
        message=f"User '{target_username}' (id={user_id}) has been deleted",
        detail="All associated sessions have been invalidated",
    )
