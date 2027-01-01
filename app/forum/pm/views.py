from django.shortcuts import get_object_or_404
from django.views.generic import View, ListView, CreateView
from django.urls import reverse_lazy, reverse
from django.http import HttpResponseRedirect
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, OuterRef, Q, Subquery

from user.models import ForumUser
from .models import Conversation, Message
from .forms import ConversationForm, MessageForm


# Helper stuff
def pm_counter(request, c):
    """Increment conversation recipient's pm counter"""
    c.participants.exclude(pk=request.user.pk).update(
        pmUnreadCount=F('pmUnreadCount') + 1)


# PM views
class PMTopView(LoginRequiredMixin, ListView):
    model = Conversation
    paginate_by = 30
    paginate_orphans = 2

    def get_queryset(self):
        self.request.user.pmUnreadCount = 0  # For the alert of this page
        ForumUser.objects.filter(pk=self.request.user.pk).update(
            pmUnreadCount=0)
        messages = Message.objects.filter(conversation=OuterRef('pk'))\
            .order_by('-created')
        return Conversation.objects\
            .filter(participants=self.request.user)\
            .annotate(
                shown_count=Count('messages',
                                  filter=Q(messages__shown=True)),
                latest_id=Subquery(messages.values('pk')[:1]),
                latest_shown_id=Subquery(
                    messages.filter(shown=True).values('pk')[:1]),
            ).order_by('-modified')\
            .prefetch_related('participants')  # Meta.ordering is ignored

    def get_context_data(self, **kwargs):
        """Attach latest shown message and read status to conversations."""
        context = super().get_context_data(**kwargs)
        conversations = context['object_list']
        latest = Message.objects.select_related('author').in_bulk(
            [c.latest_shown_id for c in conversations if c.latest_shown_id])
        read = set(self.request.user.pmReadCaret.filter(
            pk__in=[c.latest_id for c in conversations if c.latest_id],
        ).values_list('pk', flat=True))
        for c in conversations:
            c.latest_shown = latest.get(c.latest_shown_id)
            c.is_read = c.latest_id in read
        return context


class MessageView(LoginRequiredMixin, ListView):

    """Display conversation list of messages"""
    model = Message
    paginate_by = 30
    paginate_orphans = 2

    def get(self, request, *args, **kwargs):
        self.c = get_object_or_404(
            Conversation, pk=kwargs['pk'], participants=request.user)
        # Handle user read caret
        m = self.c.messages.last()
        caret = request.user.pmReadCaret.filter(conversation=self.c).first()
        if m and caret != m:
            if caret:
                request.user.pmReadCaret.remove(caret)
            request.user.pmReadCaret.add(m)
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        return Message.objects.filter(conversation=self.c).all()

    def get_context_data(self, **kwargs):
        "Pass recipient to context"
        context = super().get_context_data(**kwargs)
        context['recipient'] = self.c.participants.exclude(
            pk=self.request.user.pk).first()
        context['conversation'] = self.c
        return context


class SwitchConversationStatus(LoginRequiredMixin, View):
    """Mark message as unread."""

    def post(self, request, *args, **kwargs):
        self.c = get_object_or_404(
            Conversation, pk=kwargs['pk'], participants=request.user)

        caret = request.user.pmReadCaret.filter(conversation=self.c).first()
        if caret:
            request.user.pmReadCaret.remove(caret)
        else:
            m = self.c.messages.last()
            if m:
                request.user.pmReadCaret.add(m)
        return HttpResponseRedirect(reverse('pm:top'))


class NewConversation(LoginRequiredMixin, CreateView):
    model = Conversation
    form_class = ConversationForm
    success_url = reverse_lazy('pm:top')

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs.update({'user': self.request.user.pk,
                       'recipient': self.kwargs.get('recipient', 0)})
        return kwargs

    def form_valid(self, form):
        recipient = self.request.POST['recipient']
        # Check if conversation already exists
        query = Conversation.objects\
            .filter(participants=self.request.user)\
            .filter(participants=recipient)
        if query:
            c = query.get()
        else:  # Create the conversation
            c = Conversation()
            c.save()
            c.participants.add(self.request.user, recipient)
        # Complete the message and save it
        form.instance.conversation = c
        form.instance.author = self.request.user
        m = form.save()
        # Add read caret for the author
        self.request.user.pmReadCaret.add(m)
        pm_counter(self.request, c)
        return HttpResponseRedirect(self.success_url)


@login_required
@require_POST
def NewMessage(request, pk):
    c = get_object_or_404(Conversation, pk=pk, participants=request.user)
    form = MessageForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Le message est vide.")
        return HttpResponseRedirect(reverse('pm:msg', kwargs={'pk': pk}))
    m = Message.objects.create(
        conversation=c,
        author=request.user,
        content_plain=form.cleaned_data['content_plain'])
    pm_counter(request, c)
    qs = '?page=last#' + str(m.pk)
    return HttpResponseRedirect(
        reverse_lazy('pm:msg', kwargs={'pk': pk}) + qs)


class DeleteMessage(LoginRequiredMixin, View):
    """Authors may delete their own messages."""

    def post(self, request, *args, **kwargs):
        m = get_object_or_404(
            Message, pk=kwargs['pk'], author=request.user,
            conversation__participants=request.user)
        c = m.conversation
        m.shown = False
        m.save()
        # Set conversation modified timestamp again in case
        # the latest message was the one deleted
        latest_message_shown = c.messages.filter(shown=True)\
            .order_by('created').last()
        if latest_message_shown:
            c.modified = latest_message_shown.created
            c.save()
            return HttpResponseRedirect(reverse('pm:msg', args=[c.pk]))
        # If no message is shown return to top
        return HttpResponseRedirect(reverse('pm:top'))


# Search form
@login_required
def GetConversation(request):
    """Conversation search form (GET: a search is safe and idempotent)"""
    query = request.GET.get('query', '').strip()
    if not query:
        messages.error(request, "Aucun utilisateur trouvé.")
        return HttpResponseRedirect(reverse_lazy('pm:top'))

    u = ForumUser.objects.exclude(username=request.user)\
        .filter(username__istartswith=query)
    if u.count() == 1:
        c = Conversation.objects.filter(participants=request.user)\
            .filter(participants=u.get())
        if c.count() == 1:
            c = c.get()
            qs = '?page=last#' + str(c.messages.latest().pk)
            return HttpResponseRedirect(
                reverse_lazy('pm:msg', kwargs={'pk': c.pk}) + qs)
        else:
            messages.error(
                request,
                ("Il n'existe pas de conversation avec"
                    " cet utilisateur : {:s}.".format(u.get().username))
            )
    elif u.count() > 1:
        messages.error(
            request,
            "Plusieurs utilisateurs possibles : {:s}.".format(
                ", ".join([user.username for user in u]))
        )
    else:
        messages.error(request, "Aucun utilisateur trouvé.")
    return HttpResponseRedirect(reverse_lazy('pm:top'))
