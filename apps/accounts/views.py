import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.tokens import default_token_generator
from django.db import IntegrityError, transaction
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .emailing import EmailDeliveryError, send_password_reset_email
from .google_oauth import (
    GoogleVerificationUnavailable,
    InvalidGoogleToken,
    verify_google_id_token,
)
from .serializers import (
    DetailResponseSerializer,
    GoogleLoginSerializer,
    LogoutRequestSerializer,
    PasswordResetConfirmResponseSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    PublicUserSerializer,
    RegisterSerializer,
    TokenPairResponseSerializer,
)

logger = logging.getLogger(__name__)


class RegisterView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(request=RegisterSerializer, responses={201: TokenPairResponseSerializer})
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        refresh = RefreshToken.for_user(user)
        return Response(
            {
                "user": PublicUserSerializer(user).data,
                "access": str(refresh.access_token),
                "refresh": str(refresh),
            },
            status=status.HTTP_201_CREATED,
        )


class LoginSerializer(TokenObtainPairSerializer):
    username_field = get_user_model().USERNAME_FIELD


class LoginView(TokenObtainPairView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    serializer_class = LoginSerializer


class GoogleLoginView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "google_auth"

    @extend_schema(
        request=GoogleLoginSerializer,
        responses={200: TokenPairResponseSerializer, 401: DetailResponseSerializer},
        tags=["Authentication"],
    )
    def post(self, request):
        serializer = GoogleLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            identity = verify_google_id_token(serializer.validated_data["id_token"])
        except InvalidGoogleToken:
            return Response({"detail": "The Google credential is invalid or expired."}, status=status.HTTP_401_UNAUTHORIZED)
        except GoogleVerificationUnavailable:
            logger.warning("Google ID-token verification is unavailable.")
            return Response({"detail": "Google sign-in is temporarily unavailable."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        user, conflict = self._get_or_create_user(identity)
        if conflict:
            return Response(
                {"detail": "This Google account cannot be linked to the existing account."},
                status=status.HTTP_409_CONFLICT,
            )
        if not user.is_active:
            return Response({"detail": "This account is inactive."}, status=status.HTTP_403_FORBIDDEN)

        refresh = RefreshToken.for_user(user)
        return Response(
            {
                "user": PublicUserSerializer(user).data,
                "access": str(refresh.access_token),
                "refresh": str(refresh),
            }
        )

    @staticmethod
    def _get_or_create_user(identity):
        User = get_user_model()
        subject = identity["sub"]
        email = identity["email"]

        with transaction.atomic():
            user = User.objects.select_for_update().filter(google_sub=subject).first()
            if user is None:
                user = User.objects.select_for_update().filter(email__iexact=email).first()
            if user is None:
                try:
                    with transaction.atomic():
                        user = User.objects.create_user(
                            email=email,
                            password=None,
                            full_name=identity["full_name"],
                            google_sub=subject,
                            role=User.Role.CUSTOMER,
                        )
                except IntegrityError:
                    user = User.objects.select_for_update().filter(google_sub=subject).first()
                    if user is None:
                        user = User.objects.select_for_update().filter(email__iexact=email).first()
                    if user is None:
                        raise
            if user.google_sub and user.google_sub != subject:
                return user, True
            if not user.google_sub:
                user.google_sub = subject
                user.save(update_fields=["google_sub"])

        return user, False


class RefreshView(TokenRefreshView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    serializer_class = TokenRefreshSerializer


class LogoutView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(request=LogoutRequestSerializer, responses={204: None})
    def post(self, request):
        serializer = LogoutRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        refresh = RefreshToken(serializer.validated_data["refresh"])
        if str(refresh.get("user_id")) != str(request.user.pk):
            return Response({"detail": "Refresh token does not belong to this user."}, status=status.HTTP_403_FORBIDDEN)
        refresh.blacklist()
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(responses=PublicUserSerializer)
    def get(self, request):
        return Response(PublicUserSerializer(request.user).data)


class PasswordResetRequestView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "password_reset"

    @extend_schema(
        request=PasswordResetRequestSerializer,
        responses={202: DetailResponseSerializer},
        tags=["Authentication"],
    )
    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = (
            get_user_model()
            .objects.filter(
                email__iexact=serializer.validated_data["email"],
                is_active=True,
            )
            .first()
        )
        if user:
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            try:
                send_password_reset_email(email=user.email, name=user.full_name, uid=uid, token=token)
            except EmailDeliveryError as exc:
                logger.error("Password-reset email delivery failed: %s", exc)
        return Response(
            {"detail": "If an account exists for that email, password reset instructions will be sent."},
            status=status.HTTP_202_ACCEPTED,
        )


class PasswordResetConfirmView(APIView):
    authentication_classes = ()
    permission_classes = (AllowAny,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "password_reset"

    @extend_schema(
        request=PasswordResetConfirmSerializer,
        responses={200: PasswordResetConfirmResponseSerializer},
        tags=["Authentication"],
    )
    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        with transaction.atomic():
            user.set_password(serializer.validated_data["password"])
            user.save(update_fields=["password"])
            for outstanding in OutstandingToken.objects.filter(user=user):
                BlacklistedToken.objects.get_or_create(token=outstanding)
            refresh = RefreshToken.for_user(user)
        return Response(
            {
                "detail": "Password reset successful. You are now signed in.",
                "user": PublicUserSerializer(user).data,
                "access": str(refresh.access_token),
                "refresh": str(refresh),
            }
        )
